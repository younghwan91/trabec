// trabec research dashboard: the picture library (그림·영상), by project and run.
// Loaded before app.js. It defines renderMedia() (called by main.js's render), galleryFind(id) and
// galleryThumb(e) (used by lightbox.js, which owns the full-size view) and trabecVer (the label
// words, for the run list and the editor's job list). At call time it uses the helpers and state of
// app.js and ui.js. Every API value reaches the page as a text node or a checked attribute.
// An "entry" is {m, r, v, k, run}: one file of GET /api/media, the folder it lies in, its state (a key
// of VER), what it shows (a key of CLASS) and the run of GET /api/runs that wrote it, or null.
"use strict";

// ---- pure helpers (tests/dashboard/test_gallery_js.py runs them under node) ----------------------
// A run folder in two parts: the segment that tells runs apart, and the rest as quiet context.
// "build/modal/drone-h3-20261222T082504Z/case-00/run" -> {name: "drone-h3", rest: "modal · case-00/run"}
function galleryRunName(folder) {
  const parts = String(folder || "").split("/").filter(Boolean);
  if (parts[0] === "build") parts.shift();
  if (!parts.length) return { name: "build", rest: "" };
  let i = parts.length - 1;
  while (i > 0 && /^(run|case-\d+)$/.test(parts[i])) i--;
  // the CLI's folder inside a Modal case repeats the case's own name (…/case-00/drone_h6)
  if (i > 1 && /^case-\d+$/.test(parts[i - 1])) i -= 2;
  const name = parts[i].replace(/-\d{8}T\d{4,6}Z?$/, "") || parts[i];
  return { name, rest: [parts.slice(0, i).join("/"), parts.slice(i + 1).join("/")].filter(Boolean).join(" · ") };
}
// A run folder as the run list names it (runs.js runName), for a picture whose run is not known: its last two
// parts without the case, the CLI's own folder in it and the time stamp. "build/photo/wrench/run" -> "wrench/run".
function galleryDir(folder) {
  const parts = String(folder || "").split("/").filter(Boolean), at = parts.findIndex(p => /^case-\d+$/.test(p));
  const own = at > 0 ? parts.slice(0, at) : parts, from = ["build", "modal"].filter((w, i) => own[i] === w).length;
  return own.slice(own.length > from ? from : 0).slice(-2).join("/").replace(/-\d{8}T\d{4,6}Z?$/, "") || "build";
}
// What an answer of the server says about a picture that could not be shown: "gone" only after a 404, "bad" for a
// file that came and is no picture, else "down": not known, so it is asked for again.
const plateWhy = (status, broken = false) => status === 404 ? "gone" : status >= 200 && status < 300 && broken ? "bad" : "down";
// The words on a plate without its picture: [which thing, what happened, what comes next].
function plateWords(why, film) {
  const [it, file] = film ? ["영상을", "영상 파일"] : ["그림을", "그림 파일"];
  return { down: [it, "불러오지 못했습니다", "30초마다 다시 시도합니다."], gone: [file + "이", "지워졌습니다", ""],
    bad: [file + "을", "읽지 못했습니다", "깨졌거나 아직 다 쓰이지 않은 파일일 수 있습니다."] }[why];
}
// A file by its place, whatever is in it now. (`id` is made from its content: another one once it is written again.)
const galleryKey = m => `${m.root}/${m.path}`;
const galleryBase = p => String(p || "").split("/").pop();
// The figure a file is a version of: media.py's _version_key (folder, picture or video, bare stem).
function galleryFigure(path) {
  const base = galleryBase(path), dot = base.lastIndexOf(".");
  let stem = (dot > 0 ? base.slice(0, dot) : base).toLowerCase();
  for (;;) {
    const next = stem.replace(/([_\-. ](v|rev|r)\d+|\s*\(\d+\)|[_\-.]\d{8}(t\d{4,6}z?)?|[_\-.](old|copy|prev))$/, "");
    if (next === stem || !next) break;
    stem = next;
  }
  return (/\.png$/i.test(base) ? "image:" : "video:") + stem;
}
// The first folder under build/, the unit of the folder filter: "lab|modal".
function galleryPlace(r) {
  const parts = String(r.folder || "").split("/").filter(Boolean);
  return r.worktree + "|" + (parts[parts[0] === "build" ? 1 : 0] || "build");
}
// What a file shows: the API's kind, except that a picture of conditions is no design, and neither is a
// picture that no run wrote. `ofRun`: the run list or a record beside the file knows its folder.
// "cond": the files of `scene edit` and `scene draft` (x.edit.png, outline.png), previews, and what lies
// in the folders that hold only conditions.
const GALLERY_COND = /(\.edit|(^|[/_\-.])(preview|outline))\.png$/i, GALLERY_COND_DIR = /(^|\/)(edits|scene-confirm|previews|agent-drafts)\//;
function galleryClass(m, ofRun) {
  if (m.media === "video") return "video";
  const file = String(m.path || "");
  if (GALLERY_COND.test(file) || GALLERY_COND_DIR.test(file)) return "cond";
  if (m.kind !== "design") return m.kind;
  return ofRun || (m.project_from && m.project_from !== "none") || /(^|\/)(design|design_final|final|final_design)\.png$/i.test(file) ? "design" : "other";
}
// The CLI's own figures of a run hold two plots of a shape: "part" (design.png, reference.png: one shape from two
// sides) or "pair" (comparison.png: the reference at the left, the design at the right, cli.py). null: any other file.
function galleryPlots(m, k) {
  const at = k === "design" && m.media === "image" && /(^|\/)(design|reference|comparison)\.png$/i.exec(String(m.path || ""));
  return at ? at[2].toLowerCase() === "comparison" ? "pair" : "part" : null;
}
// The part of the list a folder stands in: its best file decides. A design with FEM evidence comes first.
const GALLERY_PARTS = ["fem", "design", "video", "cond", "other"];
function galleryPart(list) {
  const of = e => e.v === "fem" ? 0 : { video: 2, cond: 3, other: 4 }[e.k] ?? 1;
  return GALLERY_PARTS[Math.min(...list.map(of))];
}
// Does an entry pass the filters {kind, ver, place, q}? Every word of q is in its path or its run's name.
function galleryPass(e, f) {
  if (f.kind !== "all" && e.k !== f.kind) return false;
  if (f.ver !== "all" && e.v !== f.ver) return false;
  if (f.place !== "all" && galleryPlace(e.r) !== f.place) return false;
  const text = `${e.m.root}/${e.m.path} ${e.t || ""}`.toLowerCase();
  return String(f.q || "").toLowerCase().split(/\s+/).every(w => text.includes(w));
}
// Whether a small copy of a picture (px: its RGBA bytes, w x h) is a line plot on white paper: axes, curves
// and a part in one or two plain colours. Only such a plot may be turned over in the dark (css, --plot-*):
// a render has no paper, and a colour scale would say something else when turned. Whatever is not surely a
// plot is none: a colour that fades into the paper, a wide run of hues, large greys, a paper that is not white.
function galleryPaper(px, w, h) {
  const n = w * h, hues = new Array(24).fill(0);
  let edge = 0, white = 0, grey = 0, pale = 0, sat = 0;
  for (let i = 0; i < n; i++) {
    const r = px[4 * i], g = px[4 * i + 1], b = px[4 * i + 2], hi = Math.max(r, g, b), lo = Math.min(r, g, b), c = hi - lo;
    const x = i % w, y = (i - x) / w;
    if (px[4 * i + 3] < 250) return false;  // no paper of its own
    if (lo > 250 && (!x || !y || x === w - 1 || y === h - 1)) edge++;
    if (lo > 229) white++;
    if (c < 41) { if (hi < 204) grey++; continue; }
    sat++;
    if (hi + lo > 382) pale++;
    const t = hi === r ? ((g - b) / c + 6) % 6 : hi === g ? (b - r) / c + 2 : (r - g) / c + 4;
    hues[Math.floor(4 * t) % 24]++;
  }
  if (edge < 0.9 * (2 * w + 2 * h - 4) || white < 0.6 * n || grey > 0.15 * n || pale > 0.01 * n) return false;
  // the hues in use, as runs round the circle of 15 degree steps: at most two, none wider than 45 degrees
  const used = hues.map(k => k > 0.03 * sat), start = used.indexOf(false), runs = [];
  if (start < 0) return false;
  for (let k = 1; k <= 24; k++) {
    if (!used[(start + k) % 24]) continue;
    if (k > 1 && used[(start + k - 1) % 24]) runs[runs.length - 1]++; else runs.push(1);
  }
  return runs.length <= 2 && runs.every(k => k <= 3);
}
// What a picture is best compared with: its older version, else the same figure of the next run
// down the list (an earlier design), else of a run above, else its nearest picture.
function galleryPartner(list, i, older) {
  const me = list[i], pics = e => e && e.m.media === "image" && e.m.id !== me.m.id;
  if (older && older.length && pics(older[0])) return older[0];
  const fig = galleryFigure(me.m.path), same = e => pics(e) && e.r !== me.r && galleryFigure(e.m.path) === fig;
  return list.slice(i + 1).find(same) || list.slice(0, i).reverse().find(same)
    || list.slice(i + 1).find(pics) || list.slice(0, i).reverse().find(pics) || null;
}

(() => {
  const CLASS = { design: "설계", video: "영상", still: "스틸컷", graph: "그래프", cond: "조건", other: "그 밖" };
  const PART = {  // the heads of the list's parts, and what a reader must know about one
    fem: ["FEM으로 확인한 설계"], design: ["그 밖의 실행"], video: ["영상"],
    cond: ["조건 그림", "하중과 지지를 그린 그림이며 설계가 아닙니다."], other: ["그 밖의 그림", "어느 실행의 그림인지 기록이 없습니다."],
  };
  // the CLI's own file names, in the reader's words
  const FIGURE = { design: "설계", reference: "참조 설계", comparison: "참조와 비교" };
  // The labels of dashboard/media.py's states (run_label); tests/dashboard/test_media_run_state.py
  // keeps VER, VER_TIP and RANK in step with media.RANK.
  const VER = {
    fem: "FEM 확인", fem_final: "최종 FEM 확인", synthetic: "SYNTHETIC", aborted: "중단됨 — 결과 아님", running: "진행 중 — 결과 아님",
    unconverged: "미수렴 — 결과 아님", refused: "0/1 거부 — 결과 아님", check_failed: "검사 실패 — 결과 아님",
    reference_refused: "참조 거부 — 결과 아님", mass_refused: "질량 불일치 — 결과 아님", not_a_result: "결과 아님",
    supplementary: "보조 결과(연결 보정)", unverified: "UNVERIFIED", unknown: "미상",
    given: "참조",  // no state of media.py's: a shape the run was given (the item's `given`), not what became of it
  };
  const VER_TIP = {
    fem: "수렴한 실행의 0/1 설계를 FEM으로 평가했고 검사를 통과했습니다. 수치는 실행 기록에 있습니다.",
    fem_final: "영상 끝의 최종 설계만 FEM으로 확인했습니다. 중간 프레임은 확인 대상이 아닙니다.",
    synthetic: "합성 데이터입니다. 결과가 아닙니다.",
    aborted: "실행이 끝까지 가지 못하고 멈췄습니다(오류나 제한 시간으로 끝났거나 한 시간 넘게 새 기록이 없음). 결과가 아닙니다.",
    running: "실행이 아직 끝나지 않았습니다(0/1 설계의 FEM 평가 전). 결과가 아닙니다.",
    unconverged: "최적화가 수렴하지 않은 채 멈췄습니다(반복 상한 또는 시간 상한). 결과가 아닙니다.",
    refused: "FEM 확인에서 0/1 설계가 거부되었습니다(하중과 지지가 이어지지 않는 등). 결과가 아닙니다.",
    check_failed: "0/1 설계가 연결 검사나 3D 출력 검사를 통과하지 못했습니다. 결과가 아닙니다.",
    reference_refused: "FEM 확인에서 참조 설계가 거부되어 같은 질량으로 비교한 값이 없습니다. 결과가 아닙니다.",
    mass_refused: "참조 설계와 질량이 같지 않아 이득을 말할 수 없습니다. 결과가 아닙니다.",
    not_a_result: "실행 기록에 결과가 아니라고 적혀 있습니다.",
    supplementary: "0/1 설계를 connect_cut으로 이어 붙인(연결 보정) 보조 결과입니다. 최적화가 낸 결과가 아닙니다.",
    unverified: "FEM 확인을 받지 않았거나 통과하지 못했습니다. 결과가 아닙니다.",
    unknown: "확인 기록이 없습니다. 중간 프레임, 입력, 참고 그림도 여기에 듭니다.",
    given: "실행에 주어진 참조 형상입니다. 이 실행이 낸 설계가 아닙니다.",
  };
  // 미상 although something was recorded (media.py `gap`)
  const GAP = {
    folder: "이 영상의 출처 파일이 가리키는 실행 폴더를 이 페이지에서 볼 수 없어 확인 여부를 알 수 없습니다.",
    recording: "이 영상의 출처 파일이 가리키는 기록이 이 영상과 맞지 않아 확인 여부를 알 수 없습니다.",
    unreadable: "확인 기록을 읽지 못했습니다. 파일이 깨졌거나 너무 큽니다.",
  };
  const HIDE = {
    pytest_temp: "pytest 임시 파일", partial: "인코딩 중", empty: "빈 파일", thumbnail_cache: "썸네일 캐시",
    outside_root: "루트 밖 링크", link_in_root: "따라가지 않은 폴더 링크", secret: "비밀 파일",
    unreadable: "읽을 수 없음", truncated: "파일 수 상한에서 멈춘 워크트리",
  };
  const RANK = {  // least verified first
    synthetic: 0, aborted: 1, running: 2, refused: 3, unconverged: 4, check_failed: 5,
    reference_refused: 6, mass_refused: 7, not_a_result: 8, supplementary: 9, unverified: 10,
    unknown: 11, fem_final: 12, fem: 13,
  };
  const rank = v => v === "given" ? -1 : RANK[v] ?? RANK.unknown;  // a state this page does not know counts as 미상
  // A file's mark, a key of VER, and the sentence that explains it.
  const verOf = m => m.given ? "given" : VER[m.verification] ? m.verification : "unknown";
  const verTipOf = m => verOf(m) === "unknown" && GAP[m.gap] || VER_TIP[verOf(m)];
  const least = items => items.reduce((a, m) => (rank(m.verification) < rank(a) ? m.verification : a), "fem");
  const STEP = 24;  // pictures added each time the reader nears the end of the list
  let F = null;    // the reader's choices {project, kind, ver, place, size, q}; all but q are remembered
  let P = null;    // the parts of the view that are built once
  let shown = STEP, pick = null;  // pick: the first picture of a comparison
  const groups = new Map();  // folder key -> its nodes: what did not change stays, a playing video too
  const heads = new Map();   // part -> its head

  function verChip(v, small) {
    const k = VER[v] ? v : "unknown";
    return h("span", { class: "ver " + k + (small ? " sm" : ""), title: VER_TIP[k] }, VER[k]);
  }
  function verChipFor(m, small) {
    const chip = verChip(verOf(m), small);
    chip.title = verTipOf(m);
    return chip;
  }
  const stem = m => galleryBase(m.path).replace(/(\.edit)?\.\w+$/, "");
  const figure = e => (e.k === "design" && FIGURE[stem(e.m).toLowerCase()]) || stem(e.m);
  // While the run list is missing, a design is named by what the library knows: its problem, if it has one, and its
  // folder in the run list's words. The h and the way into 3D come with the run list (runsMissing says so).
  const problemOf = r => { const p = D.media.projects.find(x => x.runs.some(y => y.run_id === r.run_id)); return p && !["other", "editor"].includes(p.id) ? p.name : null; };
  const nameless = r => { const name = problemOf(r), dir = galleryDir(r.folder); return h("span", { class: "run-id" }, h("b", null, name || dir), name ? h("span", { class: "dir" }, dir) : null); };
  // A picture's run by its problem, h and folder (ui.js runLabel); without a run, the figure and its folder.
  const label = e => e.run ? runLabel(e.run) : !D.runs ? nameless(e.r) : h("span", { class: "run-id" }, h("b", null, figure(e)), h("span", { class: "dir" }, galleryRunName(e.r.folder).name));
  window.galleryFolder = folder => nameless({ folder, run_id: null, ...((D.media && D.media.projects) || []).flatMap(p => p.runs).find(r => r.folder === folder) });
  window.runsMissing = () => D.runs || !FAILED.runs || serverLost() ? null : quietNote(`h와 [3D]는 실행 기록에서 오는데 그 기록을 불러오지 못했습니다. ${RETRY_KO}`, { lost: true, title: `/api/runs: ${FAILED.runs}` });

  // ---- pictures ------------------------------------------------------------------------------------
  // How a picture looks in the dark (css/parts.css, by its data-look): "paper" is a line plot on white, which
  // is turned over; "own" keeps its colours. The look comes from the picture itself, read once and small, and
  // is remembered by its address with the version, and its time. A film and a picture of conditions have load colours: never read.
  const LOOKS = new Map();
  function look(img, key) {
    if (!LOOKS.has(key)) {
      let paper = false;
      try {
        const w = 240, hh = Math.max(1, Math.round(w * img.naturalHeight / img.naturalWidth)), g = h("canvas", { width: w, height: hh }).getContext("2d", { willReadFrequently: true });
        g.drawImage(img, 0, 0, w, hh);
        paper = galleryPaper(g.getImageData(0, 0, w, hh).data, w, hh);
      } catch (e) { /* not readable: as it is */ }
      LOOKS.set(key, paper ? "paper" : "own");
    }
    return LOOKS.get(key);
  }
  // For every view that shows a file of the library: gives `img` its data-look, at once where it is known.
  // `then(look)` is called when it is set.
  window.galleryLook = function galleryLook(img, m, then = null) {
    const key = m.url + "|" + m.file_mtime, set = v => { img.dataset.look = v; if (then) then(v); };
    if (m.media === "video" || galleryClass(m) === "cond") set("own");
    else if (LOOKS.has(key)) set(LOOKS.get(key));
    else {
      img.dataset.look = "";  // not known yet: the dark theme waits with showing it, so nothing flashes
      if (img.complete && img.naturalWidth) set(look(img, key)); else img.addEventListener("load", () => set(look(img, key)), { once: true });
    }
    return img;
  };
  // Every picture and film of every view comes from here: the gallery, 개요, the full-size view, its strip and the
  // picture that stands in for a 3D shape. One that cannot be shown says so on its plate (data-lost and .g-none),
  // is asked for again with every refresh and when the server is back, and is a picture again when it comes.
  // `onload(el)`: it is there (each time); `onlost(why)`; `eager`: it loads at once, so a long wait is said, too;
  // `again`: the plate has room for a [다시 시도].
  const PLATES = new WeakMap(), PLATE_ROOM = 4, PLATE_SLOW = 4000, PLATE_LIMIT = 20000;
  const plateLine = [];
  let plateAsking = 0, plateStop = new AbortController();
  window.galleryPlate = function galleryPlate(m, { attrs = {}, onload = null, onlost = null, eager = false, again = false } = {}) {
    const url = mediaUrl(m.url), film = m.media === "video";
    if (!url) return h("span", { class: "g-none" }, "주소를 쓸 수 없습니다");
    const el = film ? h("video", { playsinline: true, tabindex: "-1", "data-look": "own", ...attrs }) : h("img", { alt: "", decoding: "async", draggable: "false", loading: eager ? null : "lazy", ...attrs });
    const p = { el, m, url, film, again, onlost, why: null, note: null, etag: null, asked: false, timers: [] };
    PLATES.set(el, p);
    el.addEventListener(film ? "loadedmetadata" : "load", () => { plateFound(p); if (onload) onload(el); });
    el.addEventListener("error", () => { if (el.getAttribute("src")) plateLost(p); });
    if (film) el.muted = true;
    else {
      galleryLook(el, m);
      el.src = url;
    }
    if (eager || !seenPlates) plateWait(p); else seenPlates.observe(el);
    return el;
  };
  // A wait is said after a while and ends. What loads only when it is seen is waited for from then on.
  function plateWait(p) {
    if (p.film ? p.el.readyState > 0 : p.el.complete && p.el.naturalWidth) return;
    p.timers = [setTimeout(() => plateNote(p, "slow"), PLATE_SLOW), setTimeout(() => plateLost(p), PLATE_LIMIT)];
  }
  const seenPlates = "IntersectionObserver" in window ? new IntersectionObserver(entries => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      seenPlates.unobserve(e.target);
      const p = PLATES.get(e.target);
      if (!p.why) plateWait(p);
    }
  }) : null;
  function plateNote(p, why) {  // the words beside the hidden picture; null takes them away
    const box = p.el.parentElement, host = p.el.closest("button");
    if (p.note) p.note.remove();
    p.note = null;
    p.el.hidden = !!why && (why !== "slow" || !!p.why);
    if (why && why !== "slow") p.el.dataset.lost = why; else delete p.el.dataset.lost;
    if (!why || !box) { if (host) host.removeAttribute("aria-description"); return; }
    const size = isNum(p.m.bytes) ? ` 크기는 ${(p.m.bytes / 1e6).toFixed(1)} MB입니다.` : "";
    const [it, what, next] = why === "slow" ? [p.film ? "영상을" : "그림을", "불러오는 중입니다", size.trim()] : plateWords(why, p.film);
    p.note = h("span", { class: "g-none" }, h("span", null, h("span", { class: "g-it" }, it + " "), what), next ? h("small", null, next) : null,
      p.again && why !== "slow" ? btn("다시 시도", () => {
        keepFocus(box, () => plateNote(p, "slow"), () => box.closest("[tabindex]") || box);
        plateAsk(p);
      }, { "data-f": "again" }) : null);
    p.el.after(p.note);
    if (host) host.setAttribute("aria-description", `${it} ${what}. ${next}`.trim());  // its name covers what stands in it
  }
  function plateFound(p) {
    p.timers.forEach(clearTimeout);
    const was = p.why;
    p.why = null;
    p.etag = null;
    p.tried = false;
    if (p.note) plateNote(p, null);
    if (was) for (const q of platesLost()) if (fileOf(q.url) === fileOf(p.url)) plateAsk(q);  // the same picture elsewhere
  }
  function plateLost(p, why = null) {
    p.timers.forEach(clearTimeout);
    const first = !p.why;
    p.why = why || p.why || "down";
    plateNote(p, p.why);
    if (p.onlost) p.onlost(p.why);
    if (first && !why) plateAsk(p);  // the browser does not say why: the server does
  }
  // ---- a file that was written again ----
  // `el` holds the new picture or film and what is said about it, `old` the same of the file before. They change
  // places once the new one can be shown (or cannot, or takes long): never a blank, never an old picture under new words.
  // An old one that shows nothing yet is not waited for, and the newest of several that come for it wins. `done`:
  // after the change, also when `old` has gone meanwhile.
  const swapping = new WeakMap();  // old -> what comes in its place
  const plateShows = el => el.localName === "video" ? el.readyState > 0 : el.complete && !!el.naturalWidth;
  window.gallerySwap = function gallerySwap(old, el, done = null) {
    const all = box => box.matches("img, video") ? [box] : [...box.querySelectorAll("img, video")], here = all(old);
    swapping.set(old, el);
    const go = () => {
      if (swapping.get(old) !== el) return;
      swapping.delete(old);
      if (old.isConnected && old !== el) keepFocus(old.parentElement, () => old.replaceWith(el));
      if (done) done();
    };
    if (!old.isConnected || !here.length || !here.some(plateShows)) { go(); return; }
    Promise.all(all(el).map(plateHere)).then(go);
  };
  function plateHere(el) {  // resolves when `el`, which is not on the page yet, can be shown or was given up
    return new Promise(done => {
      const film = el.localName === "video";
      setTimeout(done, PLATE_SLOW);
      el.addEventListener("error", done, { once: true });
      if (film) {
        if (posters) posters.unobserve(el);
        el.addEventListener("loadeddata", done, { once: true });
        el.preload = "metadata";
        if (!el.getAttribute("src")) el.src = el.dataset.src;
      } else {
        el.loading = "eager";
        el.decode().then(done, () => { if (el.complete) done(); });
      }
    });
  }
  const platesLost = () => [...document.querySelectorAll("[data-lost]")].map(el => PLATES.get(el)).filter(Boolean);
  // A few at a time. The first that gets no answer sends the others home: they come again with the next refresh.
  function plateAsk(p) {
    if (p.asked) return;
    p.asked = true;
    plateLine.push(p);
    plateNext();
  }
  function plateNext() {
    while (plateAsking < PLATE_ROOM && plateLine.length) {
      const p = plateLine.shift();
      if (!p.el.isConnected) { p.asked = false; continue; }
      plateAsking++;
      plateTry(p).then(answered => {
        if (!answered) for (const q of plateLine.splice(0)) { q.asked = false; if (!q.why) plateLost(q, "down"); }
      }).finally(() => { plateAsking--; p.asked = false; plateNext(); });
    }
  }
  async function plateTry(p) {  // whether the server answered
    const ask = method => fetch(p.url, { method, cache: "no-cache", signal: AbortSignal.any([AbortSignal.timeout(PLATE_LIMIT), plateStop.signal]) });
    let r = null, broken = false;
    try {
      if (p.film || p.why === "bad") {
        r = await ask("HEAD");
        if (p.why === "bad" && r.ok && !p.film && p.etag && r.headers.get("etag") === p.etag) { plateNote(p, "bad"); return true; }  // the same broken file
      }
      if (!p.film && (!r || r.ok)) {
        r = await ask("GET");
        if (r.ok) { const blob = await r.blob(); try { (await createImageBitmap(blob)).close(); } catch (e) { broken = true; } }
      }
    } catch (e) { r = null; }
    if (!r || !r.ok || broken) {
      p.etag = r && broken ? r.headers.get("etag") : null;
      plateLost(p, plateWhy(r ? r.status : 0, broken));
      return !!r;
    }
    if (p.film && p.why === "down" && p.tried) p.why = "bad";  // it is there and was refused twice: no film
    p.tried = true;
    if (p.film) { if (!p.el.getAttribute("src")) p.el.src = p.el.dataset.src || p.url; p.el.load(); } else p.el.src = p.url;
    return true;
  }
  // Every lost picture once more: with each refresh (several draws, one for each source), and at once when the
  // server is back (main.js).
  let platesAt = 0, platesTimer = 0;
  window.galleryAgain = (now = false) => {
    if (!now && Date.now() - platesAt < REFRESH_MS / 2) return;
    platesAt = Date.now();
    if (!now) { platesLost().forEach(plateAsk); return; }
    plateStop.abort();  // what still waits for the server as it was before
    plateStop = new AbortController();
    setTimeout(() => platesLost().forEach(plateAsk), 50);
  };
  // A video loads nothing until it scrolls into view; then the frame at 0.5 s is its poster.
  const posters = "IntersectionObserver" in window ? new IntersectionObserver(entries => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      posters.unobserve(e.target);
      e.target.preload = "metadata";
      e.target.src = e.target.dataset.src;
    }
  }, { rootMargin: "200px" }) : null;
  function thumb(m) {
    if (m.media !== "video" || !mediaUrl(m.url)) return galleryPlate(m);
    const v = galleryPlate(m, { attrs: { preload: "none", "data-src": mediaUrl(m.url) + "#t=0.5" } });
    if (posters) posters.observe(v); else v.src = v.dataset.src;
    return [v, h("span", { class: "g-play" }, glyph("play"))];
  }
  // Where a figure stands small, it is cut to the part in it (cut.js); the full-size view shows the file. Every other
  // file is shown whole: films, pictures of conditions, graphs, whatever is not surely such a figure.
  // `half`: which plot stands for the file where there is room for one; a comparison is always both of its shapes.
  const plots = e => mediaUrl(e.m.url) ? galleryPlots(e.m, e.k) : null;
  const small = (e, aspect, half = "left") => plots(e) ? partPicture(mediaUrl(e.m.url), e.m, { aspect, half: plots(e) === "pair" ? "both" : half, eager: false }) : thumb(e.m);
  // what the cut takes away and the reader needs: which half is which
  const halves = e => plots(e) === "pair" ? h("span", { class: "g-halves" }, h("span", null, "참조"), h("span", null, "설계")) : null;
  // Whether the head above the tiles has just said this picture's mark; one that says something else is as large as ever.
  const saidAbove = e => !!e.run && (flagBadges(e.run).length ? flagBadges(e.run).some(b => b.textContent === VER[e.v]) : e.v === (notResult(e.run) || "fem"));
  function tile(e) {
    const m = e.m, vid = m.media === "video", name = figure(e);
    const quietly = e.k !== "design" && !vid ? CLASS[e.k] || e.k : null;
    const pic = h("button", { type: "button", class: "g-pic pic", "data-id": m.id, onclick: () => openLb(e, entriesFor(e), { play: vid }),
      "aria-label": galleryName(e, vid ? "재생" : "크게 보기") }, small(e, 50 / 27, "both"), halves(e));
    // the words under a picture open it, too, with the focus on the picture
    return h("div", { class: "g-tile", title: `${m.root}/${m.path}`, onclick: ev => { if (!ev.target.closest("button")) { pic.focus({ preventScroll: true }); pic.click(); } } }, pic,
      h("div", { class: "g-cap" },
        h("span", { class: "g-meta" }, h("b", null, name), verChipFor(m, saidAbove(e)), quietly ? h("span", null, quietly) : null,
          m.places > 1 ? h("span", { title: "같은 파일이 있는 곳:\n" + (m.copies || []).map(c => `${c.root}/${c.path}`).join("\n") }, `${m.places}곳에 있음`) : null),
        vid ? null : btn("비교", () => choose(e), { icon: "compare", quiet: true, class: "g-cmp", "data-cmp": m.id, "aria-pressed": String(!!pick && pick.m.id === m.id), "aria-label": galleryName(e, "비교에 담기") })));
  }

  // ---- comparing: the first [비교] waits for a second one ---------------------------------------------
  function choose(e) {
    if (pick && pick.m.id !== e.m.id) {
      const first = pick;
      setPick(null);  // what opens now speaks for itself
      saidForget();
      openLb(first, entriesFor(first), { other: e });
    } else setPick(pick ? null : e);
  }
  function setPick(e) {
    const old = pick;
    pick = e;
    for (const b of P.list.querySelectorAll("[data-cmp]")) b.setAttribute("aria-pressed", String(!!e && b.dataset.cmp === e.m.id));
    // the tray goes away with its [취소]: back to the picture that was in it
    keepFocus(P.tray, () => {
      P.tray.hidden = !e;
      fill(P.tray, e ? [label(e), " ", h("span", { class: "hint" }, "함께 볼 그림의 [비교]를 누르세요"), btn("취소", () => setPick(null), { quiet: true, "data-f": "cancel" })] : null);
    }, () => old && P.list.querySelector(`[data-cmp="${CSS.escape(old.m.id)}"]`) || P.search);
    said(e ? `${galleryName(e)}, 비교에 담았습니다. 함께 볼 그림의 [비교]를 누르세요.` : "비교를 취소했습니다.");
  }

  // ---- the list --------------------------------------------------------------------------------------
  const project = () => D.media.projects.find(p => p.id === F.project);
  let runAt = new Map(), runsSeen = null;
  function runOfFolder(root, folder) {  // ui.js runOf, asked once per folder and list of runs
    if (runsSeen !== D.runs) { runsSeen = D.runs; runAt = new Map(); }
    const key = root + "|" + folder;
    if (!runAt.has(key)) runAt.set(key, runOf(root, folder + "/file"));
    return runAt.get(key);
  }
  function entry(m, r) {
    const run = runOfFolder(r.worktree, r.folder), known = (r.items || []).some(x => x.verification !== "unknown");
    return { m, r, run, v: verOf(m), k: galleryClass(m, !!run || known), t: run ? runTitle(run) : "" };
  }
  // the verified picture first, then the design before what it is compared with
  const first = e => e.v === "fem" ? 0 : e.k === "design" && figure(e) === FIGURE.design ? 1 : 2;
  const entries = r => (r.items || []).map(m => entry(m, r)).sort((a, b) => first(a) - first(b));
  const olderOf = r => (r.older_items || []).map(m => entry(m, r));
  // The filtered folders in the order of the list: [{r, part, list, old}], newest first in each part.
  function ordered(p, f = F) {
    const out = [];
    for (const r of p.runs) {
      const list = entries(r).filter(e => galleryPass(e, f)), old = olderOf(r).filter(e => galleryPass(e, f));
      if (list.length || old.length) out.push({ r, list, old, part: galleryPart(list.length ? list : old) });
    }
    return out.sort((a, b) => GALLERY_PARTS.indexOf(a.part) - GALLERY_PARTS.indexOf(b.part));
  }
  // The pictures the full-size view walks through: the filtered list, or everything in the project
  // when the entry is not in it (an older version, a link to a picture the filters hide).
  function entriesFor(e) {
    const has = list => list.some(x => x.m.id === e.m.id);
    const p = D.media.projects.find(x => x.runs.some(r => r.run_id === e.r.run_id && [...entries(r), ...olderOf(r)].some(o => o.m.id === e.m.id)));
    if (!p) return [e];  // gone from the library since it was drawn
    const now = p.id === F.project ? ordered(p).flatMap(g => g.list) : [];
    if (has(now)) return now;
    const all = ordered(p, { kind: "all", ver: "all", place: "all", q: "" }).flatMap(g => g.list);
    return has(all) ? all : p.runs.flatMap(r => [...entries(r), ...olderOf(r)]);
  }
  // The children of `box` become `want`, moving only what differs: the rest keeps focus, pictures and playback.
  function sync(box, want) {
    want.forEach((el, i) => { if (box.children[i] !== el) box.insertBefore(el, box.children[i] || null); });
    while (box.children.length > want.length) box.lastElementChild.remove();
  }
  // The tiles of `list` in `grid`; `had` (a file's place -> {sig, el}) keeps the ones that did not change.
  function drawTiles(grid, had, list) {
    sync(grid, list.map(e => {
      const sig = JSON.stringify([e.m, e.k, e.t, saidAbove(e)]), key = galleryKey(e.m), old = had.get(key);
      if (old && old.sig === sig) return old.el;
      const now = { sig, el: tile(e) };
      had.set(key, now);
      if (!old || !old.el.isConnected) return now.el;
      const { el } = now, was = now.el = old.el;  // the old tile stands until the new picture is here
      gallerySwap(was, el, () => { now.el = el; });
      return now.el;
    }));
  }
  function groupHead(g, many) {
    const { r } = g, e = (g.list[0] || g.old[0]), run = e.run, n = galleryRunName(r.folder), path = `${r.worktree}/${r.folder}`;
    const rest = [many ? r.worktree : null, n.rest].filter(Boolean).join(" · ");
    if (!run) return [h("h3", { title: path }, D.runs ? h("span", { class: "run-id" }, h("b", null, n.name)) : nameless(r)), h("span", { class: "g-rest", title: rest || null }, D.runs ? rest : many ? r.worktree : null), h("span", { class: "g-when num" }, when(r.time))];
    const no = notResult(run), j = runVerdict(run) === "result" ? jWords(run) : null;
    return [h("h3", null, runLabel(run)), many ? h("span", { class: "g-rest", title: r.worktree }, r.worktree) : null,
      // the run's own state, in the run list's words; each picture under it carries its own
      h("span", { class: "g-marks" }, flagBadges(run).length ? flagBadges(run) : verChipOf(run, no || "fem", true)),
      j ? h("span", { class: "num" }, ["J/J0\u00a0" + j, runVolumeTold(run)].filter(Boolean).join(" · ")) : null,
      h("span", { class: "g-when num" }, when(r.time)),
      h("span", { class: "g-go" },
        run.design ? way3d(run) : null,
        btn("실행 기록", () => openRun(run), { icon: "runs", quiet: true, "aria-label": `${runHeard(run, true)}, 실행 기록`, title: "이 실행의 수치와 기록" }))];
  }
  function group(g, many, room) {  // room: how many of its pictures are drawn by now
    const { r } = g, key = F.project + "|" + r.run_id, k = "mold:" + key, run = (g.list[0] || g.old[0]).run;
    let had = groups.get(key);
    if (!had) {
      had = { head: h("div", { class: "g-head" }), grid: h("div", { class: "g-grid" }), tiles: new Map(), sig: null, oldSig: null, prev: null };
      had.el = h("section", { class: "g-run", "aria-label": run ? `${runTitle(run)} ${runName(run)}` : galleryRunName(r.folder).name }, had.head, had.grid);
      groups.set(key, had);
    }
    const sig = JSON.stringify([r.time, many, !D.runs, run && [runTitle(run), runVerdict(run), notResult(run), run.j_ratio, runVolumeTold(run), run.design && [fileOf(run.design.url), run.design.too_large], NOT_RESULT_FLAGS.map(f => run[f])]]);
    if (had.sig !== sig) { had.sig = sig; fill(had.head, groupHead(g, many)); }
    had.grid.hidden = !g.list.length;
    drawTiles(had.grid, had.tiles, g.list.slice(0, room));
    const oldSig = JSON.stringify(g.old.map(e => e.m));
    if (had.oldSig !== oldSig) {
      had.oldSig = oldSig;
      if (had.prev) had.prev.remove();
      had.prev = null;
      if (g.old.length) {
        const prev = had.prev = h("details", { class: "more", "data-k": k }, h("summary", null, `이전 판 ${g.old.length}개`));
        const draw = () => { if (prev.open && prev.children.length < 2) prev.append(h("div", { class: "g-grid" }, g.old.map(tile))); };
        prev.addEventListener("toggle", draw);
        if (OPEN.has(k)) { prev.open = true; draw(); }
        had.el.append(prev);
      }
    }
    return had.el;
  }
  function partHead(part, all) {
    const own = all.filter(g => g.part === part), n = own.reduce((k, g) => k + g.list.length, 0);
    const what = [part === "fem" || part === "design" ? `실행 ${own.length}건` : null, part === "video" ? `${n}개` : `그림 ${n}개`].filter(Boolean).join(" · ");
    let el = heads.get(part);
    if (!el) heads.set(part, el = h("div", { class: "g-part" }));
    if (el.dataset.what !== what) {
      el.dataset.what = what;
      fill(el, secTitle(PART[part][0], what), PART[part][1] ? h("p", null, PART[part][1]) : null);
    }
    return el;
  }
  function drawList() {
    const p = project(), all = p ? ordered(p) : [], many = p ? new Set(p.runs.map(r => r.worktree)).size > 1 : false;
    const parts = new Set(all.map(g => g.part)), want = [];
    let room = shown, last = null;
    for (const g of all) {
      if (room <= 0) break;
      if (g.part !== last && (parts.size > 1 || PART[g.part][1]))
        want.push(partHead(g.part, all));
      last = g.part;
      want.push(group(g, many, room));
      room -= Math.max(1, g.list.length);
    }
    if (!all.length) want.push(!p
      ? emptyState("아직 그림이 없습니다", "실행이 build 폴더에 그림이나 영상을 남기면 여기에 나타납니다.")
      : !p.count ? emptyState("아직 그림이 없습니다", "이 프로젝트의 실행이 그림이나 영상을 남기면 여기에 나타납니다.")
      : emptyState("찾는 그림이 없습니다", null, btn("모두 보기", () => keepFocus(P.root, clear, () => P.search))));
    P.found = !p ? "" : all.length ? `그림·영상 ${all.reduce((n, g) => n + g.list.length, 0)}개` : "찾는 그림이 없습니다.";
    sync(P.list, want);
    P.end.hidden = room > 0;
    const left = p ? p.count - p.runs.reduce((n, r) => n + (r.items || []).length, 0) : 0;
    P.capped.hidden = left <= 0;
    P.capped.textContent = left > 0 ? `그림·영상 ${p.count}개 가운데 최근 ${p.count - left}개만 보여 줍니다.` : "";
    if (!P.end.hidden && P.near) { P.near.unobserve(P.end); P.near.observe(P.end); }  // still in sight: fires again
  }

  // ---- controls ----------------------------------------------------------------------------------------
  function change(part) {
    Object.assign(F, part);
    const { q, ...keep } = F;
    setPref("gallery.view", keep);
    shown = STEP;
    draw();
    if (!("size" in part)) said(P.found);  // how many are left, also none; the 30 s refresh says nothing
  }
  function clear() { P.search.value = ""; change({ kind: "all", ver: "all", place: "all", q: "" }); }
  // Draws a control again only when its choices changed, and gives the focus back to the same one.
  function redraw(box, key, make) {
    const sig = JSON.stringify(key);
    if (box.dataset.sig === sig) return;
    box.dataset.sig = sig;
    const at = box.contains(document.activeElement) ? document.activeElement.dataset.v : undefined;
    fill(box, make());
    if (at === undefined) return;
    const again = [...box.querySelectorAll("button, select")].find(b => b.dataset.v === at);
    if (again) again.focus();
  }
  const tabId = id => "ptab-" + String(id).replace(/[^\w-]/g, "_");
  // The cover: the most trusted picture, designs first, newest first among equals.
  function cover(p) {
    let best = null;
    const score = e => (e.v === "fem" ? 200 : e.k === "design" ? 100 : 0) + rank(e.v);
    for (const r of p.runs) for (const e of entries(r)) if (e.m.media === "image" && (!best || score(e) > score(best))) best = e;
    return best;
  }
  const COVERS = new Map();  // project -> {sig, el}: its cover stays while the file and its mark do
  function coverOf(p, e) {
    const c = e && e.m, sig = JSON.stringify(c && [c.url, verOf(c), c.gap]), old = COVERS.get(p.id);
    if (old && old.sig === sig) return old.el;
    const now = { sig, el: h("span", { class: "g-cover pic" }, c ? [small(e, 13 / 7), verChipFor(c, true)] : glyph("play")) };
    COVERS.set(p.id, now);
    if (!old || !old.el.isConnected) return now.el;
    const { el } = now, was = now.el = old.el;
    gallerySwap(was, el, () => { now.el = el; });
    return now.el;
  }
  function drawTabs() {
    const ps = [...D.media.projects].sort((a, b) => !a.count - !b.count);  // empty projects last
    P.tabs.hidden = ps.length < 2;  // a choice of one is no choice
    const faces = ps.map(p => [p, cover(p)]), files = faces.map(([p, e]) => [p, e && e.m]);
    redraw(P.tabs, files.map(([p, c]) => [p.id, p.name, p.count, c && c.url, c && verOf(c), c && c.gap]), () => files.map(([p, c], i) =>
      h("button", { type: "button", role: "tab", class: "ptab" + (p.count ? "" : " zero"), id: tabId(p.id), "data-v": p.id, "aria-controls": "media-panel",
        "aria-label": [p.name, `그림·영상 ${p.count}개`, c ? `대표 그림 ${VER[verOf(c)]}` : null].filter(Boolean).join(", "),
        onclick: () => change({ project: p.id, place: "all" }) },
        p.count ? coverOf(p, faces[i][1]) : null,
        h("span", { class: "g-name" }, p.name), h("span", { class: "n num" }, String(p.count)))));
    for (const t of P.tabs.children) {
      const on = t.dataset.v === F.project;
      t.classList.toggle("on", on);
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
    }
    // named after its tab, or after what it shows where there is no choice and so no tab
    const p = project();
    P.panel.setAttribute("role", P.tabs.hidden ? "group" : "tabpanel");
    if (P.tabs.hidden || !p) P.panel.removeAttribute("aria-labelledby"); else P.panel.setAttribute("aria-labelledby", tabId(p.id));
    P.panel.setAttribute("aria-label", p ? `${p.name} 그림·영상` : "그림·영상");
  }
  function drawFilters() {
    const p = project(), all = p ? p.runs.flatMap(entries) : [];
    P.controls.hidden = !all.length;
    if (F.kind !== "all" && !CLASS[F.kind]) F.kind = "all";  // remembered from an older page
    const kinds = Object.keys(CLASS).filter(k => k === F.kind || all.some(e => e.k === k));
    P.kind.hidden = kinds.length < 2 && F.kind === "all";
    redraw(P.kind, [kinds, F.kind], () => segmented("종류", [["all", "전체"], ...kinds.map(k => [k, CLASS[k]])], F.kind, kind => change({ kind })));
    const n = {};
    for (const e of all) n[galleryPlace(e.r)] = (n[galleryPlace(e.r)] || 0) + 1;
    const places = Object.keys(n).sort(), trees = [...new Set(places.map(x => x.split("|")[0]))];
    if (F.place !== "all" && !n[F.place]) F.place = "all";
    P.place.hidden = places.length < 2;
    redraw(P.place, [n, F.place], () => {
      const opt = x => h("option", { value: x }, `${x.split("|")[1]} (${n[x]})`);
      const s = h("select", { class: "g-select", "data-v": "place", "aria-label": "폴더", onchange: e => change({ place: e.target.value }) }, h("option", { value: "all" }, "모든 폴더"),
        trees.length > 1 ? trees.map(t => h("optgroup", { label: t }, places.filter(x => x.startsWith(t + "|")).map(opt))) : places.map(opt));
      s.value = F.place;
      return s;
    });
    // the states in sight with their counts, most trusted first
    const c = {};
    for (const e of all) if (galleryPass(e, { ...F, ver: "all" })) { c[e.v] = (c[e.v] || 0) + 1; }
    if (F.ver !== "all" && !c[F.ver]) c[F.ver] = 0;
    const states = Object.keys(c).sort((a, b) => rank(b) - rank(a));
    P.states.hidden = states.length < 2 && F.ver === "all";
    redraw(P.states, [c, F.ver], () => {
      const s = h("select", { class: "g-select", "data-v": "ver", "aria-label": "확인 상태", onchange: e => change({ ver: e.target.value }) }, h("option", { value: "all" }, "모든 상태"),
        states.map(v => h("option", { value: v }, `${VER[v]} (${c[v]})`)));
      s.value = F.ver;
      return s;
    });
  }
  function hiddenLine(hd) {
    if (!hd) return null;
    const parts = Object.entries(hd.reasons || {}).filter(([, n]) => n > 0).map(([k, n]) => `${HIDE[k] || k} ${n}`);
    const out = [hd.count ? `숨긴 파일 ${hd.count}개(${parts.join(" · ")}).` : null,
      hd.excluded_dirs > 0 ? `제외 폴더 ${hd.excluded_dirs}곳은 열어 보지 않습니다.` : null].filter(Boolean);
    if (!out.length) return null;
    const names = Object.entries(hd.excluded_names || {}).map(([k, n]) => `${k} ${n}`).join(", ");
    return h("span", { title: names ? "제외 폴더: " + names : null }, out.join(" "));
  }

  function build() {
    const search = searchBox("이름으로 찾기", F.q, q => change({ q }), () => P.list.querySelectorAll(".g-pic"));
    P = { note: h("div"), tabs: h("div", { class: "ptabs", role: "tablist", "aria-label": "프로젝트" }), kind: h("div"), place: h("div"),
      states: h("div"), search: search.querySelector("input"),
      list: h("div", { class: "g-list" }), end: h("div", { class: "g-end", "aria-hidden": "true" }), capped: h("p", { class: "foot" }), hidden: h("p", { class: "foot" }),
      tray: h("div", { class: "g-tray compare-bar", role: "group", "aria-label": "비교할 그림", hidden: true }) };
    P.controls = h("div", { class: "g-controls" },
      h("div", { class: "toolbar" }, search, P.kind, P.states, P.place,
        h("div", { class: "push" }, segmented("그림 크기", [["big", "크게"], ["small", "작게"]], F.size, size => change({ size })))));
    P.panel = h("div", { id: "media-panel", role: "tabpanel" }, P.controls, P.list, P.end, P.capped);
    P.root = h("div", { class: "g-root" }, P.note, P.tabs, P.panel, P.hidden, P.tray);
    if ("IntersectionObserver" in window) {
      P.near = new IntersectionObserver(es => { if (es.some(e => e.isIntersecting) && !P.end.hidden) { shown += STEP; drawList(); } }, { rootMargin: "900px" });
    } else shown = Infinity;
    groups.clear();
    heads.clear();
    fill($("media"), P.root);
  }
  function draw() {
    P.root.dataset.size = F.size;
    if (pick) pick = galleryNow(pick);  // what waits to be compared, as it is now
    drawTabs();
    drawFilters();
    drawList();
  }

  window.renderMedia = function renderMedia() {
    const M = D.media;
    galleryAgain();
    // the words under a lost picture say every 30 s, also while the answers stay the same and nothing is drawn
    platesTimer = platesTimer || setInterval(() => { if (!document.hidden) galleryAgain(); }, REFRESH_MS);
    dispatchEvent(new Event("fileschanged"));  // what is open over the page (lightbox.js, view3d.js) follows its files
    if (!M || !Array.isArray(M.projects)) {
      P = null;
      if (FAILED.media) fill($("media"), quiet("media"));
      else if (!$("media").querySelector("[data-wait]")) fill($("media"), waitLine("media"));  // else index.html's own line and plates
      return;
    }
    if (!F) F = { project: null, kind: "all", ver: "all", place: "all", size: "big", ...pref("gallery.view", {}), q: "" };
    if (!M.projects.some(p => p.id === F.project)) F.project = (M.projects.find(p => p.count > 0) || M.projects[0] || {}).id || null;
    if (!P || !P.root.isConnected) build();
    fill(P.note, runsMissing(), leftOut("media"));
    fill(P.hidden, hiddenLine(M.hidden));
    draw();
    dispatchEvent(new Event("medialist"));  // view3d.js may wait for a run's picture
  };

  // For lightbox.js: the entry of a picture id anywhere in the library, with the list around it.
  // `show` also opens its project under the full-size view.
  window.galleryFind = function galleryFind(id, show) {
    for (const p of (D.media && D.media.projects) || []) for (const r of p.runs) {
      const e = [...entries(r), ...olderOf(r)].find(x => x.m.id === id);
      if (!e) continue;
      if (show && F.project !== p.id) change({ project: p.id, place: "all" });
      return { entry: e, list: entriesFor(e) };
    }
    return null;
  };
  // The same file as `e` in the newest answer, or `e` itself when the library does not hold it any more.
  let places = new Map(), placesOf = null;
  window.galleryNow = function galleryNow(e) {
    if (placesOf !== D.media) {
      placesOf = D.media;
      places = new Map(((D.media && D.media.projects) || []).flatMap(p => p.runs).flatMap(r => [...(r.items || []), ...(r.older_items || [])].map(m => [galleryKey(m), [m, r]])));
    }
    const at = places.get(galleryKey(e.m));
    return at ? entry(...at) : e;
  };
  // The full-size view closed at this picture: it is in the window and has the focus. One the filters hide,
  // or an older version still folded away, has no tile; then nothing moves.
  window.galleryReveal = function galleryReveal(id) {
    if (!P || !project()) return;
    let n = 0;
    for (const g of ordered(project())) {
      const i = g.list.findIndex(e => e.m.id === id);
      if (i < 0) { n += Math.max(1, g.list.length); continue; }
      if (n + i >= shown) { shown = n + i + STEP; drawList(); }
      break;
    }
    const el = P.list.querySelector(`.g-pic[data-id="${CSS.escape(id)}"]`);
    if (!el) return;
    const r = el.getBoundingClientRect();
    if (r.top < 0 || r.bottom > innerHeight - (parseFloat(getComputedStyle(document.documentElement).scrollPaddingBottom) || 0)) el.scrollIntoView({ block: "center", behavior: "instant" });
    el.focus({ preventScroll: true });
  };
  window.galleryOlder = e => olderOf(e.r).filter(o => o.m.id !== e.m.id && galleryFigure(o.m.path) === galleryFigure(e.m.path)
    && o.m.path.split("/").slice(0, -1).join("/") === e.m.path.split("/").slice(0, -1).join("/"));
  // A picture's one name, wherever it stands: its run (problem, h, folder), which figure it is, and its state,
  // since a shape that is no result says so in its name, too. act: what the control does with it.
  window.galleryName = (e, act = "") => {
    const dir = e.run ? runName(e.run) : D.runs ? galleryRunName(e.r.folder).name : [problemOf(e.r), galleryDir(e.r.folder)].filter(Boolean).join(", ");
    return [e.run ? runTitle(e.run) : null, dir, [figure(e), act].filter(Boolean).join(" "), VER[verOf(e.m)]].filter(Boolean).join(", ").replace(/\u00a0/g, " ");
  };
  // The picture of a run's own design, for where its shape cannot be shown (view3d.js), or null.
  window.galleryOfRun = function galleryOfRun(run) {
    for (const p of (D.media && D.media.projects) || []) for (const r of p.runs) for (const e of entries(r))
      if (e.run && e.run.id === run.id && e.k === "design" && e.m.media === "image" && figure(e) === FIGURE.design) return e;
    return null;
  };
  window.galleryThumb = e => small(e, 50 / 27);
  window.gallerySearch = () => { if (P && !P.controls.hidden) P.search.focus(); };
  window.galleryWhat = e => ({ label: label(e), figure: figure(e), rest: e.run ? runName(e.run) : galleryRunName(e.r.folder).name, kind: CLASS[e.k] || e.k });
  // The run list and the problem editor's job list show a label in these same words (they hold
  // none of their own): the word, its tooltip, and the chip as the gallery draws it.
  window.trabecVer = Object.freeze({
    word: v => VER[VER[v] ? v : "unknown"],
    tip: v => VER_TIP[VER[v] ? v : "unknown"],
    chip: (v, small) => verChip(v, small),
    // of a file of the library, which may be a given shape or a record that leads nowhere
    of: verOf, tipFor: verTipOf, chipFor: verChipFor,
  });
})();
