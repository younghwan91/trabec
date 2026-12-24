// trabec research dashboard: the picture library (그림·영상), by project and run.
// Loaded before app.js. It defines renderMedia() (called by main.js's render), galleryFind(id) and
// galleryThumb(m) (used by lightbox.js, which owns the full-size view) and trabecVer (the label
// words, for the run list and the editor's job list). At call time it uses the helpers and state of
// app.js and ui.js. Every API value reaches the page as a text node or a checked attribute.
// An "entry" is {m, r, v}: one file of GET /api/media, the run it belongs to and its state (a key of VER).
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
// Does an entry pass the filters {kind, ver, place, q}? Every word of q is in its path or project run.
function galleryPass(e, f) {
  if (f.kind !== "all" && e.m.kind !== f.kind) return false;
  if (f.ver !== "all" && e.v !== f.ver) return false;
  if (f.place !== "all" && galleryPlace(e.r) !== f.place) return false;
  const text = `${e.m.root}/${e.m.path}`.toLowerCase();
  return String(f.q || "").toLowerCase().split(/\s+/).every(w => text.includes(w));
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
  const KIND = { design: "설계 그림", video: "영상", still: "장면 스틸", graph: "그래프" };
  // The labels of dashboard/media.py's states (run_label); tests/dashboard/test_media_run_state.py
  // keeps VER, VER_TIP and RANK in step with media.RANK.
  const VER = {
    fem: "FEM 확인", fem_final: "최종 FEM 확인", synthetic: "SYNTHETIC", aborted: "중단됨 — 결과 아님", running: "진행 중",
    unconverged: "미수렴 — 결과 아님", refused: "0/1 거부 — 결과 아님", check_failed: "검사 실패 — 결과 아님",
    reference_refused: "참조 거부 — 결과 아님", mass_refused: "질량 불일치 — 결과 아님", not_a_result: "결과 아님",
    supplementary: "보조 결과(연결 보정)", unverified: "UNVERIFIED", unknown: "미상",
  };
  const VER_TIP = {
    fem: "수렴한 실행의 0/1 설계를 FEM으로 평가했고 검사를 통과했습니다. 그 수치가 기록에 있습니다.",
    fem_final: "영상 끝의 최종 설계만 FEM으로 확인했습니다. 중간 프레임은 확인 대상이 아닙니다.",
    synthetic: "합성 데이터입니다. 결과가 아닙니다.",
    aborted: "실행이 끝나지 않은 채 한 시간 넘게 아무것도 기록하지 않았습니다 (중단·시간 초과). 결과가 아닙니다.",
    running: "실행이 아직 끝나지 않았습니다 (0/1 설계의 FEM 평가 전). 결과가 아닙니다.",
    unconverged: "최적화가 수렴하지 않고 멈췄습니다 (단계 상한 또는 시간 상한). 결과가 아닙니다.",
    refused: "FEM이 0/1 설계를 거부했습니다 (하중과 지지가 이어지지 않는 등). 결과가 아닙니다.",
    check_failed: "0/1 설계가 검사(연결·출력 가능)를 통과하지 못했습니다. 결과가 아닙니다.",
    reference_refused: "FEM이 참조 설계를 거부해 같은 질량 비교가 없습니다. 결과가 아닙니다.",
    mass_refused: "참조와 질량이 같지 않아 이득을 보고하지 않습니다. 결과가 아닙니다.",
    not_a_result: "실행 기록(runtime.json의 status)이 결과가 아니라고 적었습니다.",
    supplementary: "0/1 설계를 connect_cut으로 이어 붙인(연결 보정) 보조 결과입니다. 최적화가 낸 결과가 아닙니다.",
    unverified: "FEM 확인이 없거나 거부되었습니다.",
    unknown: "이 파일에 대한 FEM 근거가 없습니다 (중간 프레임·입력·참고 그림 포함).",
  };
  const HIDE = {
    pytest_temp: "pytest 임시", partial: "인코딩 중", empty: "빈 파일", thumbnail_cache: "썸네일 캐시",
    outside_root: "루트 밖 링크", link_in_root: "따라가지 않은 폴더 링크", secret: "비밀 파일",
    unreadable: "읽을 수 없음", truncated: "파일 수 상한에서 멈춘 워크트리",
  };
  const RANK = {  // least verified first
    synthetic: 0, aborted: 1, running: 2, unconverged: 3, refused: 4, check_failed: 5,
    reference_refused: 6, mass_refused: 7, not_a_result: 8, supplementary: 9, unverified: 10,
    unknown: 11, fem_final: 12, fem: 13,
  };
  const rank = v => RANK[v] ?? RANK.unknown;  // a state this page does not know counts as 미상
  const least = items => items.reduce((a, m) => (rank(m.verification) < rank(a) ? m.verification : a), "fem");
  const STEP = 5;  // run groups added each time the reader nears the end of the list
  let F = null;    // the reader's choices {project, kind, ver, place, size, q}; all but q are remembered
  let P = null;    // the parts of the view that are built once
  let shown = STEP, pick = null;  // pick: the first picture of a comparison
  const groups = new Map();       // run key -> {sig, el}: a run that did not change keeps its nodes

  function verChip(v, small) {
    const k = VER[v] ? v : "unknown";
    return h("span", { class: "ver " + k + (small ? " sm" : ""), title: VER_TIP[k] }, VER[k]);
  }
  const stem = m => galleryBase(m.path).replace(/\.\w+$/, "");

  // ---- pictures ------------------------------------------------------------------------------------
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
    const url = mediaUrl(m.url);
    if (!url) return h("span", { class: "g-none" }, "주소를 쓸 수 없습니다");
    if (m.media !== "video") {
      const img = h("img", { src: url, alt: "", loading: "lazy", decoding: "async", draggable: "false" });
      img.addEventListener("error", () => img.replaceWith(h("span", { class: "g-none" }, "불러오지 못했습니다")));
      return img;
    }
    const v = h("video", { preload: "none", playsinline: true, muted: true, tabindex: "-1", "data-src": url + "#t=0.5" });
    v.muted = true;
    if (posters) posters.observe(v); else v.src = v.dataset.src;
    return [v, h("span", { class: "g-play" }, glyph("play"))];
  }
  function tile(e) {
    const m = e.m, vid = m.media === "video", name = stem(m);
    const quietly = m.kind !== "design" && !vid ? KIND[m.kind] || m.kind : null;
    return h("div", { class: "g-tile" },
      h("button", { type: "button", class: "g-pic", "data-id": m.id, onclick: () => openLb(e, entriesFor(e), { play: vid }),
        "aria-label": `${name} ${vid ? "재생" : "크게 보기"}, ${VER[m.verification] || VER.unknown}` }, thumb(m)),
      h("div", { class: "g-cap" },
        h("b", { title: `${m.root}/${m.path}` }, name),
        h("span", { class: "g-meta" }, verChip(m.verification), quietly ? h("span", null, quietly) : null,
          m.places > 1 ? h("span", { title: "같은 파일이 있는 곳:\n" + (m.copies || []).map(c => `${c.root}/${c.path}`).join("\n") }, `${m.places}곳에 있음`) : null),
        vid ? null : btn("비교", () => choose(e), { quiet: true, class: "g-cmp", "data-cmp": m.id, "aria-pressed": String(!!pick && pick.m.id === m.id), "aria-label": name + " 비교에 담기" })));
  }

  // ---- comparing: the first [비교] waits for a second one ---------------------------------------------
  function choose(e) {
    if (pick && pick.m.id !== e.m.id) {
      const first = pick;
      setPick(null);
      openLb(first, entriesFor(first), { other: e });
    } else setPick(pick ? null : e);
  }
  function setPick(e) {
    pick = e;
    for (const b of P.list.querySelectorAll("[data-cmp]")) b.setAttribute("aria-pressed", String(!!e && b.dataset.cmp === e.m.id));
    P.tray.hidden = !e;
    fill(P.tray, e ? [h("span", null, h("b", null, stem(e.m)), " ", h("span", { class: "muted" }, galleryRunName(e.r.folder).name)),
      h("span", null, "함께 볼 그림의 [비교]를 누르세요"), btn("취소", () => setPick(null))] : null);
  }

  // ---- the list --------------------------------------------------------------------------------------
  const project = () => D.media.projects.find(p => p.id === F.project);
  const entry = (m, r) => ({ m, r, v: VER[m.verification] ? m.verification : "unknown" });
  const entries = r => (r.items || []).map(m => entry(m, r));
  const visible = r => entries(r).filter(e => galleryPass(e, F));
  const olderOf = r => (r.older_items || []).map(m => entry(m, r));
  // The pictures the full-size view walks through: the filtered list, or everything in the project
  // when the entry is not in it (an older version, a link to a picture the filters hide).
  function entriesFor(e) {
    const has = list => list.some(x => x.m.id === e.m.id);
    const p = D.media.projects.find(x => x.runs.some(r => r.run_id === e.r.run_id && [...entries(r), ...olderOf(r)].some(o => o.m.id === e.m.id)));
    if (!p) return [e];  // gone from the library since it was drawn
    const now = p.id === F.project ? p.runs.flatMap(visible) : [];
    if (has(now)) return now;
    const all = p.runs.flatMap(entries);
    return has(all) ? all : p.runs.flatMap(r => [...entries(r), ...olderOf(r)]);
  }
  function group(r, many) {
    const list = visible(r), old = olderOf(r).filter(e => galleryPass(e, F));
    if (!list.length && !old.length) return null;
    const key = F.project + "|" + r.run_id, sig = JSON.stringify([r.time, r.worktree, many, list.map(e => e.m), old.map(e => e.m)]);
    const had = groups.get(key);
    if (had && had.sig === sig) return had.el;
    const n = galleryRunName(r.folder), k = "mold:" + key;
    let prev = null;
    if (old.length) {
      prev = h("details", { class: "more", "data-k": k }, h("summary", null, `이전 판 ${old.length}개`));
      const draw = () => { if (prev.open && prev.children.length < 2) prev.append(h("div", { class: "g-grid" }, old.map(tile))); };
      prev.addEventListener("toggle", draw);
      if (OPEN.has(k)) { prev.open = true; draw(); }
    }
    const el = h("section", { class: "g-run", "aria-label": n.name },
      h("div", { class: "g-head" },
        h("h3", { title: `${r.worktree}/${r.folder}` }, n.name),
        h("span", { class: "g-rest" }, [many ? r.worktree : null, n.rest].filter(Boolean).join(" · ")),
        // the chip speaks for the files shown under the active filters: the least verified of them
        verChip(least((list.length ? list : old).map(e => e.m)), true),
        h("span", { class: "g-when num" }, when(r.time))),
      list.length ? h("div", { class: "g-grid" }, list.map(tile)) : null, prev);
    groups.set(key, { sig, el });
    return el;
  }
  function drawList() {
    const p = project(), all = p ? p.runs.filter(r => [...entries(r), ...olderOf(r)].some(e => galleryPass(e, F))) : [];
    const many = p ? new Set(p.runs.map(r => r.worktree)).size > 1 : false;
    let want = all.slice(0, shown).map(r => group(r, many)).filter(Boolean);
    if (!all.length) want = [!p
      ? emptyState("아직 그림이 없습니다", "실행이 build 폴더에 그림이나 영상을 남기면 여기에 나타납니다.")
      : !p.count ? emptyState("아직 그림이 없습니다", "이 프로젝트의 실행이 그림이나 영상을 남기면 여기에 나타납니다.")
      : emptyState("조건에 맞는 그림이 없습니다", null, btn("조건 지우기", clear))];
    // only what differs moves: an unchanged run keeps its place, its focus and its loaded pictures
    want.forEach((el, i) => { if (P.list.children[i] !== el) P.list.insertBefore(el, P.list.children[i] || null); });
    while (P.list.children.length > want.length) P.list.lastElementChild.remove();
    P.end.hidden = all.length <= shown;
    P.capped.hidden = !(p && p.capped && all.length <= shown);
    P.capped.textContent = p && p.capped ? `최근 ${p.shown}개까지만 보여 줍니다. 이 프로젝트에는 모두 ${p.count}개가 있습니다.` : "";
    if (!P.end.hidden && P.near) { P.near.unobserve(P.end); P.near.observe(P.end); }  // still in sight: fires again
  }

  // ---- controls ----------------------------------------------------------------------------------------
  function change(part) {
    Object.assign(F, part);
    const { q, ...keep } = F;
    setPref("gallery.view", keep);
    shown = STEP;
    draw();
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
    const score = m => rank(m.verification) * 2 + (m.kind === "design" ? 1 : 0);
    for (const r of p.runs) for (const m of r.items || []) if (m.media === "image" && (!best || score(m) > score(best))) best = m;
    return best;
  }
  function drawTabs() {
    const ps = [...D.media.projects].sort((a, b) => !a.count - !b.count);  // empty projects last
    P.tabs.hidden = !ps.length;
    const faces = ps.map(p => [p, cover(p)]);
    redraw(P.tabs, faces.map(([p, c]) => [p.id, p.name, p.count, c && c.id, c && c.verification]), () => faces.map(([p, c]) =>
      h("button", { type: "button", role: "tab", class: "ptab" + (p.count ? "" : " zero"), id: tabId(p.id), "data-v": p.id, "aria-controls": "media-panel",
        onclick: () => change({ project: p.id, place: "all" }) },
        p.count ? h("span", { class: "g-cover" }, c ? [thumb(c), verChip(c.verification, true)] : glyph("play")) : null,
        h("span", { class: "g-name" }, p.name), h("span", { class: "n num" }, String(p.count)))));
    for (const t of P.tabs.children) {
      const on = t.dataset.v === F.project;
      t.classList.toggle("on", on);
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
    }
    if (project()) P.panel.setAttribute("aria-labelledby", tabId(F.project));
  }
  function drawFilters() {
    const p = project(), all = p ? p.runs.flatMap(entries) : [];
    P.controls.hidden = !all.length;
    const kinds = Object.keys(KIND).filter(k => k === F.kind || all.some(e => e.m.kind === k));
    P.kind.hidden = kinds.length < 2 && F.kind === "all";
    redraw(P.kind, [kinds, F.kind], () => segmented("종류", [["all", "전체"], ...kinds.map(k => [k, KIND[k]])], F.kind, kind => change({ kind })));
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
    // the states in sight with their counts: a legend and a filter in one, most trusted first
    const c = {};
    for (const e of all) if (galleryPass(e, { ...F, ver: "all" })) { c[e.v] = (c[e.v] || 0) + 1; }
    if (F.ver !== "all" && !c[F.ver]) c[F.ver] = 0;
    const states = Object.keys(c).sort((a, b) => rank(b) - rank(a));
    redraw(P.states, [states, c, F.ver], () => states.map(v => h("button", { type: "button", class: "g-state", "data-v": v, "aria-pressed": String(F.ver === v),
      onclick: () => change({ ver: F.ver === v ? "all" : v }) }, verChip(v), h("span", { class: "num" }, String(c[v])))));
  }
  function hiddenLine(hd) {
    if (!hd) return null;
    const parts = Object.entries(hd.reasons || {}).filter(([, n]) => n > 0).map(([k, n]) => `${HIDE[k] || k} ${n}`);
    const out = [hd.count ? `숨긴 파일 ${hd.count}개 (${parts.join(" · ")}).` : null,
      hd.excluded_dirs > 0 ? `제외 폴더 ${hd.excluded_dirs}곳은 열어 보지 않습니다.` : null].filter(Boolean);
    if (!out.length) return null;
    const names = Object.entries(hd.excluded_names || {}).map(([k, n]) => `${k} ${n}`).join(", ");
    return h("span", { title: names ? "제외 폴더: " + names : null }, out.join(" "));
  }

  function build() {
    const search = searchBox("이름으로 찾기", F.q, q => change({ q }));
    P = { note: h("div"), tabs: h("div", { class: "ptabs", role: "tablist", "aria-label": "프로젝트" }), kind: h("div"), place: h("div"),
      states: h("div", { class: "g-states", role: "group", "aria-label": "확인 상태" }), search: search.querySelector("input"),
      list: h("div", { class: "g-list" }), end: h("div", { class: "g-end", "aria-hidden": "true" }), capped: h("p", { class: "foot" }), hidden: h("p", { class: "foot" }),
      tray: h("div", { class: "g-tray", role: "status", hidden: true }) };
    P.controls = h("div", { class: "g-controls" },
      h("div", { class: "toolbar" }, search, P.kind, P.place,
        h("div", { class: "push" }, segmented("그림 크기", [["big", "크게"], ["small", "작게"]], F.size, size => change({ size })))),
      P.states);
    P.panel = h("div", { id: "media-panel", role: "tabpanel" }, P.controls, P.list, P.end, P.capped);
    P.root = h("div", { class: "g" }, P.note, P.tabs, P.panel, P.hidden, P.tray);
    if ("IntersectionObserver" in window) {
      P.near = new IntersectionObserver(es => { if (es.some(e => e.isIntersecting) && !P.end.hidden) { shown += STEP; drawList(); } }, { rootMargin: "900px" });
    } else shown = Infinity;
    groups.clear();
    fill($("media"), P.root);
  }
  function draw() {
    P.root.dataset.size = F.size;
    drawTabs();
    drawFilters();
    drawList();
  }

  let linked = false;  // the address was looked at once the first list arrived
  window.renderMedia = function renderMedia() {
    const M = D.media;
    if (!M || !Array.isArray(M.projects)) {
      P = null;
      fill($("media"), emptyState("그림 목록을 불러오지 못했습니다", "30초마다 다시 시도합니다. 계속되면 대시보드 서버가 켜져 있는지 확인하세요."),
        FAILED.media ? h("p", { class: "foot" }, `받은 오류: ${FAILED.media}`) : null);
      return;
    }
    if (!F) F = { project: null, kind: "all", ver: "all", place: "all", size: "big", ...pref("gallery.view", {}), q: "" };
    if (!M.projects.some(p => p.id === F.project)) F.project = (M.projects.find(p => p.count > 0) || M.projects[0] || {}).id || null;
    if (!P || !P.root.isConnected) build();
    fill(P.note, FAILED.media ? h("p", { class: "quiet", title: FAILED.media }, "새 목록을 불러오지 못해 마지막으로 받은 그림을 보여 줍니다.") : null);
    fill(P.hidden, hiddenLine(M.hidden));
    draw();
    if (!linked) { linked = true; lbFromAddress(); }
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
  window.galleryOlder = e => olderOf(e.r).filter(o => o.m.id !== e.m.id && galleryFigure(o.m.path) === galleryFigure(e.m.path)
    && o.m.path.split("/").slice(0, -1).join("/") === e.m.path.split("/").slice(0, -1).join("/"));
  window.galleryThumb = thumb;
  window.gallerySearch = () => { if (P && !P.controls.hidden) P.search.focus(); };
  window.galleryKind = k => KIND[k] || k;
  // The run list and the problem editor's job list show a label in these same words (they hold
  // none of their own): the word, its tooltip, and the chip as the gallery draws it.
  window.trabecVer = Object.freeze({
    word: v => VER[VER[v] ? v : "unknown"],
    tip: v => VER_TIP[VER[v] ? v : "unknown"],
    chip: (v, small) => verChip(v, small),
  });
})();
