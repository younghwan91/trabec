// trabec research dashboard: 개요: what needs the reader, what is broken, what runs, how the newest
// designs turned out.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- drawing: a part is redrawn only when what it shows changed ------------------------------------
// ovDraw(id, model, build): `model` is plain data, everything the part shows; build(model) returns
// its nodes. The 30 s refresh with the same data touches nothing, so focus, open details and loaded
// pictures stay. When it does redraw, the control with the same data-f gets the focus back.
const OV_DRAWN = {};  // id -> {sig, first}: `first` is gone once guarded() wrote its own message
function ovDraw(id, model, build) {
  const el = $(id), sig = JSON.stringify(model), was = OV_DRAWN[id];
  if (was && was.sig === sig && was.first && was.first === el.firstChild) return;
  const at = document.activeElement, key = at && el.contains(at) ? at.dataset.f : null;
  fill(el, build(model));
  OV_DRAWN[id] = { sig, first: el.firstChild };
  const again = key ? [...el.querySelectorAll("[data-f]")].find(x => x.dataset.f === key) : null;
  if (again) again.focus();
}
// A part's title is the way to its view.
function ovTitle(text, view) {
  return h("h3", { class: "ov-h" }, h("button", { type: "button", "data-f": "h:" + view + ":" + text, onclick: () => goTo(view) }, text, glyph("right")));
}

// ---- 이상 여부: 고장 (bad) and 주의 (warn), judged on the page ----------------------------------
// What each endpoint holds, with its object particle, and the view that shows it.
const OV_SOURCE = {
  state: ["진행 기록을", "research"], runs: ["실행 기록을", "runs"], spend: ["지출 기록을", "spend"], verdicts: ["판정 기록을", "research"],
  media: ["그림 목록을", "gallery"], prs: ["PR 목록을", "research"], scenes: ["장면 목록을", "inbox"],
};
const ovDown = () => ENDPOINTS.every(k => FAILED[k]);
function problems() {
  const out = [];  // {level, title, sub, at, view, raw}: `view` shows more, `raw` is for the tooltip
  // no endpoint answers: one lost server, one fault, since the last answer (the rail counts these)
  if (ovDown()) out.push({ level: "bad", title: "서버가 응답하지 않습니다", sub: "대시보드 서버와 사설망 연결을 확인해 주세요. 30초마다 다시 연결합니다.",
    at: lastOk ? new Date(lastOk).toISOString() : null, view: "overview", server: true });
  else for (const k of ENDPOINTS) if (FAILED[k]) out.push({ level: k === "prs" ? "warn" : "bad", title: `${OV_SOURCE[k][0]} 불러오지 못했습니다`,
    sub: D[k] ? "마지막으로 받은 내용을 보여 줍니다. 30초마다 다시 시도합니다." : "30초마다 다시 시도합니다.", raw: `/api/${k}: ${FAILED[k]}`, view: OV_SOURCE[k][1] });
  if (D.state && D.state.ok === false) out.push({ level: "bad", title: "진행 기록 파일을 읽지 못했습니다", sub: (D.state.errors || []).join("; "), view: "research" });
  for (const w of (D.state && D.state.warnings) || []) out.push({ level: "warn", title: "진행 기록에서 형식이 틀린 항목을 뺐습니다", sub: w, view: "research" });
  for (const w of (D.runs && D.runs.warnings) || []) out.push({ level: "warn", title: "읽지 못한 실행 폴더를 건너뛰었습니다", sub: w, view: "runs" });
  if (D.state && D.state.data) {
    const sd = D.state.data, ahead = [sd.updated_at, ...(sd.lanes || []).map(l => l.updated_at)].filter(t => t && isFuture(t));
    if (ahead.length) out.push({ level: "warn", title: "진행 기록의 시각이 미래입니다", view: "research", sub: `${ahead.length}곳 · 시간대를 확인하세요 (KST 를 UTC 로 적었을 수 있음)` });
    if (isStale(sd.updated_at)) out.push({ level: "warn", title: `진행 기록이 ${STALE_H}시간 넘게 그대로입니다`, sub: "작업이 멈췄을 수 있습니다.", at: sd.updated_at, view: "research" });
  }
  for (const k of ["runs", "spend", "verdicts"]) for (const e of (D[k] && D[k].errors) || []) out.push({ level: "bad", title: `${OV_SOURCE[k][0]} 일부 읽지 못했습니다`, sub: e, view: OV_SOURCE[k][1] });
  if (D.spend && D.spend.ledger && D.spend.ledger.error) out.push({ level: "warn", title: "지출 원장의 머리말을 읽지 못했습니다", sub: D.spend.ledger.error, view: "spend" });
  if (D.prs && D.prs.error) out.push({ level: "warn", title: "PR 목록을 가져오지 못했습니다", sub: D.prs.error, view: "research" });
  if (D.spend && D.spend.total) {
    const t = spendTotal();
    if (isNum(t.used) && isNum(t.cap) && t.used > t.cap) out.push({ level: "bad", title: "총예산을 넘었습니다", sub: `${fmtUsd(t.used)} / ${fmtUsd(t.cap)} USD`, view: "spend" });
    for (const p of phaseRows()) {
      const r = ratio(p.used, p.cap);
      if (r != null && r >= 80) out.push({ level: r > 100 ? "bad" : "warn", title: `${p.phase} 지출이 상한의 ${Math.round(r)} %입니다`, sub: `${fmtUsd(p.used)} / ${fmtUsd(p.cap)} USD`, view: "spend" });
    }
  }
  out.push(...runProblems((D.runs && D.runs.runs) || [], Date.now()));
  return out;
}
// The 주의 lines of the last 24 hours' research runs: a failed or refused run. Editor runs are
// the owner's own experiments, never research health (they show in their own group instead).
function runProblems(rs, now) {
  const out = [];
  for (const r of runGroups(rs).research) {
    if (!r.started_at || now - Date.parse(r.started_at) > DAY) continue;
    if (failed(r)) out.push({ level: "warn", title: `실행 실패 · ${r.returncode == null ? "종료 코드 없음" : "종료 코드 " + r.returncode}`, sub: runTitle(r) + " · " + r.out_dir, at: r.started_at, view: "runs" });
    else if (r.refused) out.push({ level: "warn", title: "출력 검사가 설계를 거절했습니다", sub: runTitle(r) + " · " + r.refused, at: r.started_at, view: "runs" });
  }
  return out;
}
// The headline: red with any 고장, amber while 주의 lines are listed, green only with neither.
function healthHead(bad, warn) {
  if (bad) return ["bad", "✕", `고장 ${bad}건`];
  if (warn) return ["warn", "!", `고장 없음 · 주의 ${warn}건`];
  return ["ok", "✓", "고장 없음"];
}

// ---- 지금: one sentence, then what waits and what is broken ------------------------------------------
// rows per list before the rest folds
const OV_ROWS = 3;
// What waits for the reader: each decision, then the scenes to confirm as one row (dozens are one
// sitting's work). `n` counts all of them; `known` is false without a readable state.json.
function ovWaits(decisions, scenes) {
  const ds = decisions || [], room = OV_ROWS - (scenes.length ? 1 : 0);
  const shown = ds.length > room ? ds.slice(0, room - 1) : ds, rest = ds.length - shown.length;
  const rows = shown.map(d => ({ tag: "결정", title: d.title, sub: d.options && d.options.length ? d.options.join(" / ") : d.detail || "", at: d.since || null }));
  if (rest) rows.push({ tag: "결정", title: `결정할 것이 ${rest}건 더 있습니다`, sub: ds.slice(shown.length).map(d => d.title).join(" / "), at: null });
  if (scenes.length) {
    const names = [...new Set(scenes.map(s => s.name))];
    rows.push({ tag: "확인", title: scenes.length > 1 ? `장면 ${scenes.length}건의 조건을 확인해 주세요` : `${names[0]} 장면의 조건을 확인해 주세요`,
      sub: scenes.length > 1 ? names.slice(0, 4).join(", ") + (names.length > 4 ? " 등" : "") : scenes[0].said || "", at: null });
  }
  return { n: ds.length + scenes.length, known: decisions != null, rows };
}
// The sentence, as [text, state] pieces; `health` is healthHead's answer.
function ovSentence(waits, health) {
  const w = waits.n ? `정할 것 ${waits.n}건` : waits.known ? "정할 것 없음" : "정할 것 알 수 없음";
  if (waits.known && !waits.n && health[0] === "ok") return [["정할 것도 고장도 없습니다", null]];
  return [[w + ", ", null], [health[2], health[0] === "bad" ? "bad" : null]];
}
function ovRow(r, i, kind) {
  return h("li", null, h("button", { type: "button", class: "ov-row", "data-f": `${kind}:${i}`, title: r.raw || null, onclick: () => goTo(r.view || "inbox") },
    h("span", { class: "ov-tag " + (r.level || "wait") }, r.tag || (r.level === "bad" ? "고장" : "주의")),
    h("span", { class: "ov-what" }, h("b", null, r.title), r.sub ? h("span", { class: "sub" }, r.sub) : null),
    r.at ? h("span", { class: "ov-at num" }, when(r.at)) : null, glyph("right")));
}
function ovFold(key, rows, kind) {
  const d = h("details", { class: "more", "data-k": key }, h("summary", { "data-f": key }, `${rows.length - OV_ROWS}건 더 보기`),
    h("ul", { class: "plist" }, rows.slice(OV_ROWS).map((r, i) => ovRow(r, i + OV_ROWS, kind))));
  d.open = OPEN.has(key);
  return d;
}
function ovLegend() {
  const d = h("details", { class: "more ov-legend", "data-k": "ov-legend" }, h("summary", { "data-f": "ov-legend" }, "고장과 주의의 기준"),
    h("p", null, h("b", null, "고장"), " 서버 응답 없음, 기록 읽기 오류, 총예산이나 단계 상한 초과"),
    h("p", null, h("b", null, "주의"), " 24시간 안에 실패하거나 거절된 실행, 상한의 80 % 이상 지출, 일부만 읽은 기록, 6시간 넘게 멈춘 진행 기록"));
  d.open = OPEN.has("ov-legend");
  return d;
}
function renderHealth() {
  const ps = problems(), down = ps.find(p => p.server) || null;
  const bad = ps.filter(p => p.level === "bad"), warn = ps.filter(p => p.level === "warn");
  const waits = ovWaits(D.state && D.state.data ? D.state.data.decisions_pending || [] : null, pendingScenes());
  ovDraw("health", { down, waits, ps: bad.concat(warn).filter(p => !p.server), head: healthHead(bad.length, warn.length) }, m => [
    h("h2", { class: "ov-head num" }, m.down ? h("span", { class: "bad" }, m.down.title)
      : ovSentence(m.waits, m.head).map(([t, st]) => h("span", { class: st }, t))),
    m.down ? h("p", { class: "ov-lead" }, m.down.sub, m.down.at ? [" 마지막 응답은 ", when(m.down.at), "이고, 아래는 그때 받은 내용입니다."] : null) : null,
    m.waits.rows.length || m.ps.length ? h("div", { class: "ov-lists" },
      m.waits.rows.length ? h("ul", { class: "ov-waits", "aria-label": "정할 것" }, m.waits.rows.map((r, i) => ovRow(r, i, "wait"))) : null,
      m.ps.length ? h("div", null, h("ul", { class: "plist", "aria-label": "고장과 주의" }, m.ps.slice(0, OV_ROWS).map((r, i) => ovRow(r, i, "health"))),
        m.ps.length > OV_ROWS ? ovFold("health", m.ps, "health") : null, ovLegend()) : null) : null]);
}

// ---- 새 설계: the newest runs' own pictures, and the other runs ----------------------------------------
const OV_DESIGNS = 3, OV_RUNS = 5;
const ovDir = p => String(p || "").replace(/[^/]*$/, "");
// A run writes its shape as design.png; its folder's comparison.png and reference.png show others,
// and a picture elsewhere may show only conditions. One per picture, newest first, each with the
// run whose folder (or a copy of it) holds it, or null.
function ovDesigns(media, runs) {
  const items = ((media && media.projects) || []).flatMap(p => (p.runs || []).flatMap(r => r.items || []))
    .filter(m => m.kind === "design" && m.media === "image" && /(^|\/)design\.(png|jpe?g|webp)$/.test(m.path));
  const run = new Map((runs || []).filter(r => r.design).map(r => [`${r.root}/${ovDir(r.design.path)}`, r]));
  return items.sort((a, b) => (Date.parse(b.file_mtime) || 0) - (Date.parse(a.file_mtime) || 0)).slice(0, OV_DESIGNS)
    .map(m => {
      const held = [m, ...(m.copies || [])].map(c => run.get(`${c.root}/${ovDir(c.path)}`)).filter(Boolean);
      return { m, run: held[0] || null, ids: held.map(r => r.id) };  // ids: every run this picture stands for
    });
}
// The latest runs, neighbours with the same title and outcome as one row with their count.
function ovRunRows(runs) {
  const out = [];
  for (const r of runs) {
    const key = [runTitle(r), runVerdict(r), runChip(r), ...NOT_RESULT_FLAGS.map(k => !!r[k])].join("|"), last = out[out.length - 1];
    if (last && last.key === key) last.n++;
    else out.push({ key, r, n: 1 });
  }
  return out.slice(0, OV_RUNS);
}
// Renders draw the part twice side by side (about 2:1): the tile shows the left view, enlarged.
// A picture of another shape is shown whole.
function ovFit(e) {
  const i = e.target, r = i.naturalWidth / i.naturalHeight;
  if (r < 1.8 || r > 2.05) i.classList.add("whole");
}
function ovTile({ m, run }, i) {
  const url = mediaUrl(m.url), d3 = run && mediaUrl(run.design.url) && !run.design.too_large;
  const name = run ? runTitle(run) : ovDir(m.path).replace(/\/$/, "").split("/").pop() || "설계";
  const img = url ? h("img", { src: url, alt: "", onload: ovFit }) : null;
  return h("li", null, h("button", { type: "button", class: "ov-tile", "data-f": "tile:" + i, title: `${m.root}/${m.path}`, onclick: () => d3 ? open3d(run) : goTo("gallery") },
    h("span", { class: "ov-pic" }, img),
    h("span", { class: "ov-cap" }, h("b", { class: "ov-name" }, name), h("span", { class: "ov-open" }, glyph(d3 ? "cube" : "gallery"), d3 ? "3D" : "그림")),
    h("span", { class: "ov-chips" }, window.trabecVer.chip(m.verification, true), m.editor || (run && run.editor) ? h("span", { class: "vbadge ed", title: EDITOR_TITLE }, "편집기") : null,
      run ? flagBadges(run) : null),
    h("span", { class: "ov-meta num" }, run && isNum(run.j_ratio) ? h("span", { title: ofDesign(run) ? "처음 설계 대비 목적함수, 0/1 설계의 FEM 값" : STEP_TITLE }, `J/J0 ${run.j_ratio.toFixed(3)}${ofDesign(run) ? "" : " (마지막 단계)"} · `) : null, when(m.file_mtime))));
}
function ovRunRow({ r, n }) {
  const [ink, ico, icon, word] = RUN_ST[runVerdict(r)], chip = runChip(r);
  return h("li", null,
    h("span", { class: "st" + (ink ? "" : " muted"), style: ink ? `color:var(--${ink})` : null }, h("span", { class: "ico sm " + ico }, icon), word),
    h("span", { class: "ov-run" }, h("span", { class: "t", title: r.id }, runTitle(r)), n > 1 ? h("span", { class: "muted num" }, `${n}회`) : null, flagBadges(r), chip && chip !== "unconverged" ? verChip(chip, true) : null),
    h("span", { class: "ov-at num" }, when(r.started_at)));
}
function renderHome() {
  const all = D.runs && Array.isArray(D.runs.runs) ? D.runs.runs : null, designs = ovDesigns(D.media, all);
  const shown = new Set(designs.flatMap(d => d.ids)), rs = all ? runGroups(all).research : null;
  const others = rs ? ovRunRows(rs.filter(r => !shown.has(r.id))) : [];
  ovDraw("home", { designs, others, media: !!D.media, runs: !!rs }, m => [
    h("div", { class: "ov-designs" }, ovTitle("새 설계", "gallery"),
      m.designs.length ? h("ul", null, m.designs.map(ovTile))
        : m.media ? emptyState("아직 설계 그림이 없습니다", "최적화 실행이 끝나면 그 모양이 여기에 나옵니다.")
          : h("p", { class: "quiet" }, "그림 목록을 불러오지 못했습니다.")),
    h("div", { class: "ov-runs" }, ovTitle(m.designs.length ? "그 밖의 실행" : "최근 실행", "runs"),
      m.others.length ? h("ul", null, m.others.map(ovRunRow))
        : h("p", { class: m.runs ? "muted" : "quiet" }, m.runs ? m.designs.length ? "다른 실행 기록이 없습니다." : "아직 실행 기록이 없습니다." : "실행 기록을 불러오지 못했습니다."))]);
  renderFigures();
}

// ---- 진행, 지출, 판정: figures that lead to their views --------------------------------------------------
function renderProgress() {
  const st = D.state && D.state.data;
  ovDraw("progress", st ? { o: st.overall || {}, phases: st.phases || [] } : null, m => {
    if (!m) return [ovTitle("진행", "research"), h("p", { class: "quiet" }, "진행 기록을 읽지 못했습니다.")];
    const allEst = m.o.estimate && isNum(m.o.percent) && m.phases.every(p => p.estimate);
    return [ovTitle("진행", "research"),
      h("div", { class: "ov-fig num", title: m.o.note || null }, h("b", null, fmtPct(m.o.percent)), " %", allEst ? [" ", h("span", { class: "est" }, "모두 추정")] : est(m.o.estimate && isNum(m.o.percent))),
      h("ul", { class: "ov-phases" }, m.phases.map(p => h("li", { title: p.note || null },
        h("b", null, p.id), h("span", { class: "name" }, p.name), bar(p.percent, null, true),
        h("span", { class: "num" }, fmtPct(p.percent), " %", allEst ? null : est(p.estimate && isNum(p.percent))))))];
  });
}
// problems()'s limits
const ovLevel = r => r == null ? null : r > 100 ? "bad" : r >= 80 ? "warn" : null;
function renderFigures() {
  const t = D.spend && D.spend.total ? spendTotal() : null, vs = D.verdicts && Array.isArray(D.verdicts.verdicts) ? D.verdicts.verdicts : null;
  ovDraw("ov-spend", t ? { ...t, phases: phaseRows().filter(p => p.used > 0) } : null, m => {
    if (!m) return [ovTitle("지출", "spend"), h("p", { class: "quiet" }, "지출 기록을 읽지 못했습니다.")];
    const r = ratio(m.used, m.cap), left = isNum(m.used) && isNum(m.cap) ? m.cap - m.used : null;
    if (left == null) return [ovTitle("지출", "spend"), h("p", { class: "muted" }, "아직 지출 기록이 없습니다.")];
    return [ovTitle("지출", "spend"),
      h("div", { class: "ov-fig num" }, h("b", null, fmtUsd(m.used)), ` / ${fmtUsd(m.cap, 0)} USD`, est(m.estimate),
        left < 0 ? h("span", { class: "over" }, ` · ${fmtUsd(-left)} 초과`) : ` · ${fmtUsd(left)} 남음`),
      bar(r, ovLevel(r)),
      h("ul", { class: "ov-caps" }, m.phases.map(p => {
        const q = ratio(p.used, p.cap);
        return h("li", null, h("b", null, p.phase), bar(q, ovLevel(q), true), h("span", { class: "num" }, `${fmtSpend(p.used)} / ${fmtUsd(p.cap)}`, est(p.estimate)));
      }))];
  });
  ovDraw("ov-verdicts", vs ? vs.map(v => [v.question, v.status]) : null, m => {
    if (!m) return [ovTitle("판정", "research"), h("p", { class: "quiet" }, "판정 기록을 읽지 못했습니다.")];
    return [ovTitle("판정", "research"),
      m.length ? [h("div", { class: "ov-fig num" }, h("b", null, String(m.filter(v => v[1] === "pass").length)), ` / ${m.length} 통과`),
        h("ul", { class: "ov-qs" }, m.map(([q, s]) => h("li", { title: QDEF[q] ? QDEF[q][1] : null }, h("b", null, q), h("span", { class: "name" }, QDEF[q] ? QDEF[q][0] : ""),
          h("span", { class: "vchip " + (VCLS.has(s) ? s : "unknown") }, VLAB[s] || s))))]
        : h("p", { class: "muted" }, "아직 판정이 없습니다.")];
  });
}
