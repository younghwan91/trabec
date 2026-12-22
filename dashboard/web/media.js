// trabec research dashboard: the media library (그림·영상), sorted by project and run.
// Loaded before app.js and run only through what it defines on window: renderMedia() (called by
// app.js's render), openLb(i) (the lightbox; app.js's setupLightbox wires its buttons, keys and
// swipes to it) and trabecVer (the label words, for the editor's job list). At call time it
// uses app.js's helpers and state (h, $, section, quiet, when, isNum, mediaUrl, D, FAILED, OPEN, cur).
// Every API value reaches the page as a text node or a checked attribute; nothing is parsed as HTML.
"use strict";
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
    fem: "수렴한 실행의 0/1 설계를 FEM 으로 평가했고 검사를 통과했습니다. 그 수치가 기록에 있습니다.",
    fem_final: "영상 끝의 최종 설계만 FEM 으로 확인했습니다. 중간 프레임은 확인 대상이 아닙니다.",
    synthetic: "합성 데이터입니다. 결과가 아닙니다.",
    aborted: "실행이 끝나지 않은 채 한 시간 넘게 아무것도 기록하지 않았습니다 (중단·시간 초과). 결과가 아닙니다.",
    running: "실행이 아직 끝나지 않았습니다 (0/1 설계의 FEM 평가 전). 결과가 아닙니다.",
    unconverged: "최적화가 수렴하지 않고 멈췄습니다 (단계 상한 또는 시간 상한). 결과가 아닙니다.",
    refused: "FEM 이 0/1 설계를 거부했습니다 (하중과 지지가 이어지지 않는 등). 결과가 아닙니다.",
    check_failed: "0/1 설계가 검사(연결·출력 가능)를 통과하지 못했습니다. 결과가 아닙니다.",
    reference_refused: "FEM 이 참조 설계를 거부해 같은 질량 비교가 없습니다. 결과가 아닙니다.",
    mass_refused: "참조와 질량이 같지 않아 이득을 보고하지 않습니다. 결과가 아닙니다.",
    not_a_result: "실행 기록(runtime.json 의 status)이 결과가 아니라고 적었습니다.",
    supplementary: "0/1 설계를 connect_cut 으로 이어 붙인(연결 보정) 보조 결과입니다. 최적화가 낸 결과가 아닙니다.",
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
  const CARDS = 6;  // run cards drawn open per project; the rest sit under "N개 더 보기"
  const ui = { project: null, media: "all", ver: "all", wt: "all" };
  let sig = null, LB = [];  // `cur`, the lightbox position, is app.js's (its setupLightbox reads it)

  const base = p => String(p || "").split("/").pop();
  const short = p => String(p || "").replace(/^build\//, "") || "build";
  function video(props) {  // muted as a property too, or autoplay is refused on phones
    const v = h("video", { ...props, muted: true, playsinline: true });
    v.muted = true;
    return v;
  }
  function verChip(v, small) {
    const k = VER[v] ? v : "unknown";
    return h("span", { class: "ver " + k + (small ? " sm" : ""), title: VER_TIP[k] }, VER[k]);
  }

  // Videos load nothing until they scroll into view; then the frame at 0.5 s is their poster.
  const io = "IntersectionObserver" in window ? new IntersectionObserver(entries => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      const v = e.target;
      io.unobserve(v);
      v.preload = "metadata";
      v.src = v.dataset.src + "#t=0.5";
    }
  }, { rootMargin: "200px" }) : null;
  function lazyVideo(url) {
    const v = video({ controls: true, preload: "none", "data-src": url });
    if (io) io.observe(v); else v.src = url + "#t=0.5";
    return v;
  }

  function places(m) {
    if (!(m.places > 1)) return null;
    const where = (m.copies || []).map(c => `${c.root}/${c.path}`).join("\n");
    return h("span", { class: "places", title: "같은 파일이 있는 곳:\n" + where }, `${m.places}곳에 있음`);
  }
  function tile(m) {
    const url = mediaUrl(m.url), i = LB.length;
    LB.push(m);
    const vid = m.media === "video";  // a video plays in its tile; a picture opens the lightbox
    const th = vid ? h("div", { class: "th" })
      : h("button", { type: "button", class: "th", onclick: () => openLb(i), "aria-label": base(m.path) + " 크게 보기" });
    if (url && vid) th.append(lazyVideo(url));
    else if (url) th.append(h("img", { src: url, alt: base(m.path), loading: "lazy", decoding: "async" }));
    else th.append(h("span", { class: "muted", style: "padding:8px;display:block" }, "주소를 쓸 수 없습니다"));
    return h("div", { class: "tile" + (vid ? " vid" : "") }, th,
      h("div", { class: "cap" },
        h("b", { title: `${m.root}/${m.path}` }, base(m.path)),
        h("span", { class: "meta" }, h("span", { class: "kind" }, KIND[m.kind] || m.kind), " ", verChip(m.verification, true),
          m.versions ? h("span", { class: "muted" }, ` · 판 ${m.versions + 1}개`) : null),
        h("span", { class: "meta" }, places(m),
          h("button", { type: "button", class: "big", onclick: () => openLb(i), "aria-label": "크게 보기" }, "크게"))));
  }

  const keep = m => (ui.media === "all" || (ui.media === "video") === (m.media === "video"))
    && (ui.ver === "all" || m.verification === ui.ver);
  function card(r, key) {
    const shown = (r.items || []).filter(keep);
    if (!shown.length) return null;
    const kinds = {};
    for (const m of shown) kinds[m.kind] = (kinds[m.kind] || 0) + 1;
    const older = (r.older_items || []).filter(keep);
    let old = null;
    if (older.length) {
      old = h("details", { class: "more", "data-k": "mold:" + key }, h("summary", null, `이전 판 ${older.length}개`));
      const fill = () => { if (!old.dataset.filled) { old.dataset.filled = "1"; old.append(h("div", { class: "gal old" }, older.map(tile))); } };
      old.addEventListener("toggle", () => { if (old.open) fill(); });
      if (OPEN.has("mold:" + key)) { old.open = true; fill(); }
    }
    return h("article", { class: "runcard" },
      h("div", { class: "rhead" },
        h("b", { class: "mono", title: r.run_id }, short(r.folder)),
        h("span", { class: "wt" }, r.worktree),
        h("span", { class: "muted" }, when(r.time)),
        verChip(least(shown)),  // the chip speaks for the files shown under the active filters
        Object.entries(kinds).map(([k, n]) => h("span", { class: "kb" }, `${KIND[k] || k} ${n}`))),
      h("div", { class: "gal" }, shown.map(tile)),
      old);
  }

  function select(label, value, opts, onchange) {
    const s = h("select", { "aria-label": label, onchange: e => onchange(e.target.value) },
      opts.map(([v, t]) => h("option", { value: v }, t)));
    s.value = value;
    return h("label", { class: "flt" }, h("span", null, label), s);
  }

  function hiddenLine(hd) {
    if (!hd) return null;
    const parts = Object.entries(hd.reasons || {}).filter(([, n]) => n > 0).map(([k, n]) => `${HIDE[k] || k} ${n}`);
    const ex = hd.excluded_dirs > 0
      ? `제외 폴더 ${hd.excluded_dirs}곳은 열어 보지 않습니다` +
        (hd.excluded_names ? ` (${Object.entries(hd.excluded_names).map(([k, n]) => `${k} ${n}`).join(", ")})` : "")
      : null;
    if (!parts.length && !ex) return null;
    return h("p", { class: "foot" }, hd.count ? `숨김 ${hd.count}개 (${parts.join(" · ")})` : "숨긴 파일이 없습니다", ex ? ". " + ex + "." : ".",
      " 디스크의 파일은 옮기거나 지우지 않습니다.");
  }

  function body() {
    const M = D.media, projects = M.projects;
    LB = [];
    if (!projects.some(p => p.id === ui.project)) ui.project = (projects.find(p => p.count > 0) || projects[0] || {}).id || null;
    const p = projects.find(x => x.id === ui.project);
    // tabs with arrow keys (app.js's tabKeys), each naming the one panel below (filters and list)
    const tabId = id => "ptab-" + String(id).replace(/[^\w-]/g, "_");
    const tabs = h("div", { class: "ptabs", role: "tablist", "aria-label": "프로젝트" }, projects.map(x =>
      h("button", { type: "button", role: "tab", class: "ptab" + (x.id === ui.project ? " on" : "") + (x.count ? "" : " zero"),
        id: tabId(x.id), "aria-controls": "media-panel", tabindex: x.id === ui.project ? "0" : "-1",
        "aria-selected": x.id === ui.project ? "true" : "false",
        title: x.newest ? "최근 " + new Date(x.newest).toLocaleString("ko-KR") : "아직 그림·영상이 없습니다",
        onclick: () => { ui.project = x.id; ui.wt = "all"; draw(); } },
        x.name, h("span", { class: "n num" }, String(x.count)))));
    const panel = (...kids) => h("div", { id: "media-panel", role: "tabpanel", "aria-labelledby": p ? tabId(p.id) : null }, kids);
    if (!p) return [tabs, panel(h("p", { class: "muted" }, "그림·영상이 없습니다."))];
    const wts = [...new Set(p.runs.map(r => r.worktree))].sort();
    if (ui.wt !== "all" && !wts.includes(ui.wt)) ui.wt = "all";
    const filters = h("div", { class: "filters" },
      select("종류", ui.media, [["all", "전체"], ["image", "그림"], ["video", "영상"]], v => { ui.media = v; draw(); }),
      select("확인 상태", ui.ver, [["all", "전체"], ...Object.entries(VER)], v => { ui.ver = v; draw(); }),
      select("워크트리", ui.wt, [["all", "전체"], ...wts.map(w => [w, w])], v => { ui.wt = v; draw(); }),
      h("span", { class: "muted num" }, `실행 ${p.runs.length}개 · 파일 ${p.count}개` + (p.older ? ` · 이전 판 ${p.older}개` : "") +
        (p.capped ? ` · 최근 ${p.shown}개만 보입니다` : "")));
    const cards = p.runs.filter(r => ui.wt === "all" || r.worktree === ui.wt)
      .map(r => card(r, p.id + "|" + r.run_id)).filter(Boolean);
    let list;
    if (!p.count) list = h("p", { class: "muted" }, "이 프로젝트에는 아직 그림·영상이 없습니다.");
    else if (!cards.length) list = h("p", { class: "muted" }, "조건에 맞는 그림·영상이 없습니다.");
    else {
      list = [h("div", { class: "runcards" }, cards.slice(0, CARDS))];
      if (cards.length > CARDS) {
        const k = "mcards:" + p.id;
        const d = h("details", { class: "more", "data-k": k }, h("summary", null, `실행 ${cards.length - CARDS}개 더 보기`),
          h("div", { class: "runcards" }, cards.slice(CARDS)));
        if (OPEN.has(k)) d.open = true;
        list.push(d);
      }
    }
    return [tabs, panel(filters, list)];
  }

  function draw() {
    const M = D.media;
    section("media", "그림·영상",
      ` 프로젝트 ${M.projects.filter(p => p.count).length}개 · 파일 ${isNum(M.unique) ? M.unique : "—"}개` +
      (M.hidden && M.hidden.count ? ` · 숨김 ${M.hidden.count}개` : ""),
      [quiet("media"), body(), hiddenLine(M.hidden)]);
  }

  window.renderMedia = function renderMedia() {
    const M = D.media;
    if (!M || !Array.isArray(M.projects)) {
      sig = null;
      section("media", "그림·영상", null, quiet("media") || h("p", { class: "quiet" }, "그림 목록 형식이 맞지 않습니다."));
      return;
    }
    // Rebuilding video tiles reloads them, so redraw only when the library or the error state changed.
    const s = JSON.stringify([M.projects, M.hidden, M.unique, FAILED.media || null]);
    if (s === sig) return;
    sig = s;
    draw();
  };

  function openLb(i) {  // also window.openLb: app.js's lightbox buttons, keys and swipes call it
    if (!LB.length) return;
    cur = (i + LB.length) % LB.length;
    const m = LB[cur], url = mediaUrl(m.url), lb = $("lb");
    $("lb-media").replaceChildren(!url ? h("p", { class: "quiet", style: "padding:14px" }, "이 파일 주소를 쓸 수 없습니다.")
      : m.media === "video" ? video({ src: url, controls: true, autoplay: true, loop: true })
      : h("img", { src: url, alt: base(m.path) }));
    $("lb-cap").replaceChildren(h("b", null, base(m.path)), " ", verChip(m.verification, true), " ",
      h("span", { class: "est" }, KIND[m.kind] || m.kind), h("br"),
      h("span", { class: "muted mono" }, `${m.root}/${m.path} · ${isNum(m.bytes) ? (m.bytes / 1e6).toFixed(2) + " MB" : "—"} · `, when(m.file_mtime)),
      m.places > 1 ? ` · ${m.places}곳에 있음` : "", ` · ${cur + 1}/${LB.length}`,
      // the scope of the label as text too: a phone has no hover for the chip's tooltip
      ...(VER_TIP[m.verification] ? [h("br"), h("span", { class: "muted" }, VER_TIP[m.verification])] : []));
    if (!lb.open) lb.showModal();
  }
  window.openLb = openLb;
  // The problem editor's job list shows a finished job's label in these same words (editor.js
  // holds none of its own): the word, its tooltip, and the chip as the gallery draws it.
  window.trabecVer = Object.freeze({
    word: v => VER[VER[v] ? v : "unknown"],
    tip: v => VER_TIP[VER[v] ? v : "unknown"],
    chip: (v, small) => verChip(v, small),
  });
})();
