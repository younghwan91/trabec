// trabec research dashboard: 연구: the verdicts Q1-Q4 with their evidence, and the lanes of work.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- both panels: drawn again only when their data changed -------------------------------------------
const RESEARCH_SIG = {};  // panel id -> what it was last drawn from
const RESEARCH_LISTS = {};  // the key of a list of lanes -> its element, whose unchanged rows stay (keptRows, runs.js)
// The 30 s refresh leaves an unchanged panel alone. A changed one gets new contents in `body`; the
// focus goes back to the control with the same data-f, and app.js keeps the open details (data-k).
function researchDraw(id, body, data, draw) {
  const sig = JSON.stringify(data);
  if (RESEARCH_SIG[id] === sig && body.childNodes.length) return;
  const at = body.contains(document.activeElement) ? document.activeElement.dataset.f : null;
  delete RESEARCH_SIG[id];  // a draw that throws is tried again
  fill(body, draw());
  RESEARCH_SIG[id] = sig;
  if (at) for (const el of body.querySelectorAll("[data-f]")) if (el.dataset.f === at) { el.focus({ preventScroll: true }); break; }
}
// The panel's heading, its quiet count and its body, built once (again if app.js put an error there).
function researchPanel(id, title, tool) {
  const el = $(id);
  let body = el.querySelector(".rs-body");
  if (!body) {
    body = h("div", { class: "rs-body card" });
    fill(el, h("div", { class: "rs-head" }, h("h2", { class: "sec-title" }, title, " ", h("span", { class: "muted num rs-count" })), tool ? tool() : null), body);
  }
  return { body, count: text => { el.querySelector(".rs-count").textContent = text; } };
}

// ---- 연구 질문 Q1–Q4 --------------------------------------------------------------------------------
const QDEF = {  // fixed in the spec (2026-12-20 trabec design); not data: question, criterion, what answers it
  Q1: ["FEM만 쓸 때보다 빠릅니까?", "확인된 설계를 가장 빠른 FEM 기준선보다 2배 이상 빨리 얻음(중앙값)",
    "같은 문제를 혼합 루프와 가장 빠른 FEM 기준선으로 풀어, 확인된 설계를 얻기까지 걸린 시간을 비교해야 합니다."],
  Q2: ["빨라져도 품질을 지킵니까?", "평가 변형 가운데 80% 이상에서 컴플라이언스 차이가 2% 이하",
    "평가 변형마다 혼합 루프와 FEM 기준선의 컴플라이언스를 비교해야 합니다."],
  Q3: ["불확실성 신호를 믿을 수 있습니까?", "순위 상관 0.5 이상, 나쁜 반복을 80% 이상 잡고, 고정 주기보다 나음",
    "반복마다 불확실성 신호와 실제 오차를 함께 재고, 고정 주기로 확인한 결과와 비교해야 합니다."],
  Q4: ["하중 불확실성을 넣으면 설계가 나아집니까?", "σ 하나에서라도 겹침이 0.9 미만이고 이득이 산포의 2배를 넘으면 통과",
    "하중 방향을 고정한 설계와 방향의 불확실성(σ)을 넣은 설계를 같은 하중 표본으로 비교해야 합니다."],
};
const VLAB = { pass: "통과", fail: "실패", refused: "0/1 거부", running: "진행 중", aborted: "중단됨", unknown: "판독 불가", none: "아직 없음" };
const VTONE = { fail: "st-mark bad", refused: "st-mark bad", aborted: "st-mark bad", running: "st-mark solid warn" };  // the forms these states have in every view
const VWHY = {  // why a question with a record still has no answer, or no single one
  mixed: "예제마다 결과가 다릅니다. 하나로 합치는 규칙은 등록되어 있지 않습니다.",
  refused: "FEM 확인에서 0/1 설계가 모두 거부되어 측정한 값이 없습니다. 기준에 못 미쳤다는 뜻이 아닙니다.",
  running: "아직 판정이 아닙니다. 실행이 끝나야 판정합니다.",
  aborted: "실행이 중단되어 판정이 없습니다.",
  unknown: "기록에 통과 여부나 측정값이 없어 판정할 수 없습니다.",
};
// The question's answer in a word; examples that differ are counted, never joined: "통과 2 · 실패 1".
function questionWord(v) {
  if (v.status !== "mixed") return VLAB[v.status] || v.status;
  const of = (v.examples || []).map(e => e.status);
  return Object.keys(VLAB).filter(s => of.includes(s)).map(s => `${VLAB[s]} ${of.filter(x => x === s).length}`).join(" · ");
}
// Judged: an example has an answer, whether or not all have the same.
const questionJudged = v => (v.examples || []).some(e => e.status === "pass" || e.status === "fail");
// The mark in its state's form; none and mixed have the border only, neither green nor red.
const verdictMark = (status, word = VLAB[status] || status) =>
  h("span", { class: "vchip" + (status === "none" || status === "mixed" ? "" : " " + (VTONE[status] || (status in VLAB ? status : "unknown"))) }, word);
// A supplementary result is never a verdict: how it compares with the criterion, as a reference.
const SUP_VLAB = { pass: "기준 충족(참고)", fail: "기준 미달(참고)" };
function supLine(x) {
  return [x.example && `${x.example}${x.h_mm != null ? " h\u00a0" + x.h_mm + "\u00a0mm" : ""}`,
    SUP_VLAB[x.status] || VLAB[x.status] || x.status, "판정에 쓰지 않음"].filter(Boolean).join(" · ");
}
// The evidence numbers of a q4-style result, one entry per sigma: "σ 30° IoU 0.62 · 이득 0.18 ·
// 산포 0.031", or "σ 45° 0/1 거부" when its designs were refused. Missing numbers show as "—".
function sigmaEvidence(sigmas) {
  if (!sigmas || typeof sigmas !== "object") return [];
  const f = (v, d) => isNum(v) ? v.toFixed(d).replace("-", "\u2212") : "—";
  return Object.entries(sigmas).map(([s, v]) => v && v.invalid ? `σ ${s}° 0/1 거부`
    : `σ ${s}° IoU ${f(v && v.iou, 2)} · 이득 ${f(v && v.gain, 3)} · 산포 ${f(v && v.scatter, 3)}`);
}
// The same numbers as meters: Q4's rule per sigma is iou < 0.9 and gain > 2 x scatter. The gains and limits
// of all records drawn together share one scale (`top`), so they compare; a gain below zero has an empty meter.
const GAIN_OVER_SCATTER = 2;
const gainLimit = v => v && isNum(v.scatter) ? v.scatter * GAIN_OVER_SCATTER : null;
const gainTop = all => Math.max(0.1, ...all.flatMap(sigmas => Object.values(sigmas || {}).flatMap(v => [v && v.gain, gainLimit(v)])).filter(isNum));
function sigmaMeters(sigmas, top = gainTop([sigmas])) {
  return Object.entries(sigmas && typeof sigmas === "object" ? sigmas : {}).map(([s, v]) => {
    const r = v || {};
    return r.invalid ? { s, invalid: r.invalid.reason || true }
      : { s, iou: r.iou, gain: r.gain, scatter: r.scatter, pass: r.pass, gainAt: ratio(r.gain, top), limitAt: ratio(gainLimit(r), top) };
  });
}
function researchPct(v) {
  if (!isNum(v)) return "—";
  const t = Math.abs(v * 100).toFixed(1);
  return (v < 0 && Number(t) ? "\u2212" : "") + t;
}
// A small scatter is not zero.
const researchSpread = v => isNum(v) && v > 0 && v < 0.0005 ? "<0.1" : researchPct(v);
const researchGain = x => `${researchPct(x.gain)} ± ${researchSpread(x.scatter)}`;
const researchH = r => r.h_mm != null ? `h\u00a0${r.h_mm}\u00a0mm` : null;
const researchProblem = r => [r.example || "문제 이름 없음", researchH(r)].filter(Boolean).join(" · ");
const researchFile = r => r.root && r.path ? r.root + "/" + r.path : null;
// When a record was made; only the file's time is left where neither its folder nor the record says it.
const researchAt = r => [when(r.at), r.at_from === "file" ? " (파일 시각)" : null];
const researchTip = r => [researchFile(r), ...sigmaEvidence(r.sigmas)].filter(Boolean).join("\n") || null;

// The records a question shows: for each example the one that answers (or stands for its state), under it
// the newest at every other h and what still runs; `rest` are the others.
function researchShown(v) {
  const rs = v.results || [], groups = (v.examples || []).map(e => {
    const lead = e.record ?? e.records.find(i => rs[i].status === e.status), hs = new Set([rs[lead].h_mm]);
    const under = e.records.filter(i => {
      if (i === lead || (hs.has(rs[i].h_mm) && rs[i].status !== "running")) return false;
      hs.add(rs[i].h_mm);
      return true;
    });
    return { example: e.example, status: e.status, rows: [lead, ...under] };
  });
  const shown = new Set(groups.flatMap(g => g.rows));
  return { groups, rest: rs.map((r, i) => i).filter(i => !shown.has(i) && !rs[i].supplementary) };
}
function researchSigma(x, c) {
  if (!x) return h("td", { "data-s": `σ ${c}°` }, "—");
  if (x.invalid) return h("td", { "data-s": `σ ${c}°` }, "0/1 거부");
  const meter = h("div", { class: "rs-meter", "aria-hidden": "true" }, bar(x.gainAt, null, true));
  if (x.limitAt != null) meter.append(h("i", { class: "rs-limit", style: `left:${Math.min(100, x.limitAt)}%` }));
  return h("td", { "data-s": `σ ${c}°` }, h("div", { class: "rs-val" }, h("span", { class: "num" }, researchGain(x)), meter),
    h("small", null, `겹침 ${isNum(x.iou) ? x.iou.toFixed(2) : "—"}`, x.pass === true ? " · 충족" : x.pass === false ? " · 미달" : ""));
}
// The run a record was made by, or null: found by the record's place only, never by a name.
const researchRun = r => r.root && r.path ? runOf(r.root, r.path) : null;
// A record's row opens its run as every row that opens something does; one whose run is not known does nothing.
// `name` is what the row is called by, `key` finds the button again after a redraw. The button takes the focus
// first, so that Back returns to the row however it was opened.
function researchRow(r, key, name, cls, ...cells) {
  const run = researchRun(r), open = () => openRun(researchRun(r) || run);
  return h("tr", { class: [cls, run && "opens"].filter(Boolean).join(" ") || null, title: researchTip(r), onclick: run ? e => { if (e.target.closest("button")) return; e.currentTarget.querySelector("button").focus({ preventScroll: true }); open(); } : null },
    h("th", { scope: "row", colspan: cls == null ? null : 2 }, run ? h("button", { type: "button", "data-f": `${key}|${researchFile(r)}`, "aria-label": `${runHeard(run, true)}, 실행 기록`, onclick: open }, name) : name),
    cells, h("td", { class: "rs-go" }, run ? chevron() : null));
}
const researchGo = () => h("th", { scope: "col", class: "rs-go" }, h("span", { class: "sr" }, "열기"));
function researchEvidence(v, groups) {
  const rs = v.results, all = groups.flatMap(g => g.rows.map(i => rs[i])), top = gainTop(all.map(r => r.sigmas));
  const cols = [...new Set(all.flatMap(r => Object.keys(r.sigmas || {})))].sort((a, b) => a - b);
  const row = (r, first) => {
    const at = new Map(sigmaMeters(r.sigmas, top).map(x => [x.s, x]));
    return researchRow(r, "ev", [first ? h("b", null, r.example || "문제 이름 없음") : null, h("span", { class: "muted" }, researchH(r), " · ", researchAt(r))], first ? "" : "under",
      r.status === "refused" ? h("td", { class: "rs-none", colspan: cols.length || null }, "측정한 값이 없습니다") : cols.map(c => researchSigma(at.get(c), c)),
      h("td", { class: "r" }, verdictMark(r.status)));
  };
  // the name's column is a length and a share together, so that σ 30° starts where the second half of the panel does
  return h("table", { class: "tbl bleed rs-ev" },
      h("colgroup", null, h("col", { class: "a" }), h("col", { class: "b" }), h("col", { span: cols.length || 1 }), h("col", { class: "y" }), h("col", { class: "z" })),
      h("thead", null, h("tr", null, h("th", { scope: "col", colspan: 2 }, "예제"), cols.map(c => h("th", { scope: "col" }, `σ ${c}°`)), h("th", { scope: "col", class: "r" }, "결과"), researchGo())),
      groups.map(g => h("tbody", null, g.rows.map((i, n) => row(rs[i], !n)))));
}
// The records that answer nothing: older ones, and those whose run never finished. Their words carry no colour.
function researchPast(q, rs) {
  if (!rs.length) return null;
  const key = "past-" + q, rows = rs.map(r => new Map(sigmaMeters(r.sigmas).map(x => [x.s, x])));
  const cols = [...new Set(rows.flatMap(m => [...m.keys()]))].sort((a, b) => a - b);
  const num = x => !x ? "—" : x.invalid ? "0/1 거부" : researchGain(x);
  const d = h("details", { class: "more rs-old", "data-k": key }, h("summary", { "data-f": key }, `다른 기록 ${rs.length}개`),
    h("p", { class: "rs-note" }, "예제마다 끝까지 실행되어 측정값을 남긴 가장 최근 기록을 따릅니다. 수치는 이득 ± 산포(%)입니다."),
    h("table", { class: "tbl bleed rs-past" },
      h("thead", null, h("tr", null, ["예제", "결과"].map(t => h("th", { scope: "col" }, t)), cols.map(c => h("th", { scope: "col", class: "r" }, `σ ${c}°`)), h("th", { scope: "col", class: "r" }, "시각"), researchGo())),
      h("tbody", null, rs.map((r, i) => researchRow(r, "past", researchProblem(r), null, h("td", null, VLAB[r.status] || r.status),
        cols.map(c => h("td", { class: "r num", "data-s": `σ ${c}°` }, num(rows[i].get(c)))), h("td", { class: "r muted rs-at" }, researchAt(r)))))));
  if (OPEN.has(key)) d.open = true;
  return d;
}
function researchQuestion(v) {
  // the evidence is never a supplementary result (a repaired 0/1 cut): those get a badge line
  const sup = (v.results || []).filter(x => x.supplementary), { groups, rest } = researchShown(v);
  const q = QDEF[v.question] || [v.question, "", ""], shown = groups.flatMap(g => g.rows.map(i => v.results[i]));
  const errors = [...new Set(shown.map(r => r.error).filter(Boolean))], measured = shown.some(r => r.status !== "refused" && Object.keys(r.sigmas || {}).length);
  return h("article", { class: "rs-q", "aria-labelledby": "rs-" + v.question },
    h("div", { class: "rs-verdict" }, h("span", { class: "rs-id" }, v.question), " ", verdictMark(v.status, questionWord(v))),
    h("div", { class: "rs-ask" }, h("h3", { id: "rs-" + v.question }, q[0]),
      h("p", null, h("span", { class: "rs-lab" }, "통과 기준"), " ", q[1])),
    h("div", { class: "rs-proof" },
      groups.length ? [VWHY[v.status] ? h("p", { class: "rs-why" }, VWHY[v.status]) : null, errors.map(e => h("p", { class: "err" }, String(e)))] : v.unreadable ? h("p", { class: "rs-why" }, "판정 기록이 있지만 읽지 못해 답을 알 수 없습니다.") : h("p", null, h("span", { class: "rs-lab" }, "답하려면"), " ", q[2]),
      sup.map(x => h("p", { class: "rs-sup", title: [x.label, researchFile(x)].filter(Boolean).join("\n") || null },
        h("span", { class: "vbadge sup" }, x.badge || "보조 결과(연결 보정)"), " ", supLine(x), " ", h("span", { class: "muted" }, researchAt(x)))),
      measured ? h("p", { class: "rs-note" }, "아래 수치는 이득 ± 산포(%)입니다. ", h("span", { class: "rs-key" }, "산포의 2배")) : null),
    groups.length ? researchEvidence(v, groups) : null,
    researchPast(v.question, rest.map(i => v.results[i])));
}
function renderVerdicts() {
  const p = researchPanel("verdicts", "연구 질문"), data = D.verdicts, vs = data && Array.isArray(data.verdicts) ? data.verdicts : null;
  p.count(vs ? `${vs.length}개 중 ${vs.filter(questionJudged).length}개 판정` : "");
  const errors = (data && data.errors) || [], runs = (vs || []).flatMap(v => (v.results || []).map(r => { const run = researchRun(r); return run && [run.id, runHeard(run, true)]; }));
  researchDraw("verdicts", p.body, [vs, errors, runs, quietKey("verdicts")], () => [
    quiet("verdicts"),
    leftOut("verdicts", { says: "해 아래 답에 넣지 못했습니다." }),
    vs ? (vs.length ? vs.map(researchQuestion) : emptyState("판정이 없습니다", "판정 기록이 생기면 질문마다 결과와 근거를 보여 줍니다.")) : null]);
}

// ---- 작업 갈래 ----------------------------------------------------------------------------------
const LANE = {  // [word, tone of its mark, place in the list]: what is stuck comes first, and only it is loud
  blocked: ["막힘", "bad", 0], fixing: ["수정", "warn", 1], review: ["검토", "", 2], waiting_merge: ["머지 대기", "", 3],
  in_progress: ["진행", "", 4], queued: ["대기", "", 5], done: ["완료", "", 6],
};
const PR_STATE = { open: "열림", draft: "초안", merged: "머지됨", closed: "닫힘" };
const NO_PHASE = "단계 없음";
// The lanes in groups [{ key, name, lanes }], the newest first in each state. By phase, the phases
// keep the order of the plan and the lanes that name none (or an unknown one) come last.
function laneGroups(lanes, by, phases) {
  const rank = l => (LANE[l.status] || [, , 5.5])[2];
  const sorted = lanes.slice().sort((a, b) => rank(a) - rank(b) || (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0));
  const groups = new Map(by === "phase" ? phases.map(p => [p.id, { key: p.id, name: p.name, lanes: [] }]) : []);
  for (const l of sorted) {
    const key = by === "phase" ? l.phase || NO_PHASE : l.status;
    if (!groups.has(key)) groups.set(key, { key, name: null, lanes: [] });
    groups.get(key).lanes.push(l);
  }
  const out = [...groups.values()], none = out.findIndex(g => g.key === NO_PHASE);
  if (none >= 0) out.push(...out.splice(none, 1));
  return out;
}
const laneChip = (status, small = false) => mark((LANE[status] || [status])[0], (LANE[status] || [])[1], { small, solid: status === "blocked" });
const prOfLane = (l, prs) => (l.pr != null && prs.find(p => p.number === l.pr)) || (l.branch && prs.find(p => p.head === l.branch)) || null;
function lanePr(l, prs) {
  const pr = prOfLane(l, prs);
  if (!pr) return l.pr != null ? h("span", null, `PR #${l.pr}`) : null;
  const label = `PR #${pr.number} ${PR_STATE[pr.state] || pr.state}`, href = safeHref(pr.url);
  return href ? h("a", { href, target: "_blank", rel: "noopener noreferrer", title: pr.title, "data-f": "pr-" + l.id }, label) : h("span", null, label);
}
function laneRow(l, by, prs) {
  return h("li", { class: "rs-lane", id: "lane-" + l.id, tabindex: "-1", "data-f": "lane-" + l.id },
    h("div", { class: "rs-what" }, h("div", { class: "rs-name" }, by === "phase" ? laneChip(l.status, true) : null, " ", h("span", { class: "rs-lid" }, l.id), " ", h("b", null, l.name)),
      h("p", null, l.summary)),
    l.status === "done" && /^[-–—]?$/.test(l.next || "") ? h("span") : h("p", { class: "rs-next" }, h("span", { class: "rs-lab" }, "다음"), " ", l.next || "정해지지 않았습니다"),
    h("div", { class: "rs-meta", title: l.branch || l.worktree || null }, when(l.updated_at), by === "phase" ? null : h("span", null, l.phase || NO_PHASE), lanePr(l, prs)));
}
function laneGroup(g, by, prs) {
  const open = by === "phase" ? g.lanes.filter(l => l.status !== "done") : g.key === "done" ? [] : g.lanes;
  const done = g.lanes.filter(l => l.status === "done"), key = "lanes-done-" + (by === "phase" ? g.key : "all");
  const list = (ls, name = "") => {
    const id = by + name + g.key, el = RESEARCH_LISTS[id] = RESEARCH_LISTS[id] || h("ul", { class: "rs-lanes" });
    keptRows(el, ls.map(l => ({ key: String(l.id), sig: JSON.stringify([l, prOfLane(l, prs)]), build: () => laneRow(l, by, prs) })));
    return el;
  };
  const fold = done.length ? h("details", { class: "more", "data-k": key }, h("summary", { "data-f": key }, `완료한 갈래 ${done.length}개`), list(done, "done")) : null;
  if (fold && OPEN.has(key)) fold.open = true;
  const head = by === "phase" ? [h("b", null, g.key), " ", g.name ? h("span", { class: "muted" }, g.name) : null]
    : [laneChip(g.key), " ", h("span", { class: "num muted" }, g.lanes.length)];
  return h("section", { class: "rs-group" }, h("h3", null, head),
    h("div", null, open.length ? list(open) : null, fold, g.lanes.length ? null : h("p", { class: "muted" }, "갈래가 없습니다.")));
}
// Which phase the work is in: one cell per open lane under its phase; a cell leads to its lane.
function laneMap(lanes, phases) {
  return h("div", { class: "rs-map", role: "group", "aria-label": "단계별 갈래" }, h("span", { class: "rs-lab" }, "단계"), laneGroups(lanes, "phase", phases).map(g => {
    const open = g.lanes.filter(l => l.status !== "done"), done = g.lanes.length - open.length;
    return h("div", null, h("div", { class: "rs-phase", title: g.name }, h("b", null, g.key), " ", g.name ? h("span", null, g.name) : null),
      h("div", { class: "rs-cells" }, open.map(l => {
        const word = (LANE[l.status] || [l.status])[0];
        return h("button", { type: "button", class: "is-" + l.status, title: `${l.name} · ${word}`, "aria-label": `${l.id} ${l.name}, ${word}`, "data-f": "cell-" + l.id,
          onclick: () => { const row = $("lane-" + l.id); if (row) { row.scrollIntoView({ block: "center" }); row.focus({ preventScroll: true }); } } }, l.id);
      }), done ? h("span", { class: "rs-done muted num" }, `완료 ${done}`) : null, g.lanes.length ? null : h("span", { class: "muted" }, "갈래 없음")));
  }));
}
function laneSwitch() {
  return segmented("갈래 묶기", [["status", "상태별"], ["phase", "단계별"]], pref("research.group", "status"), v => { setPref("research.group", v); renderLanes(); });
}
function renderLanes() {
  const p = researchPanel("lanes", "작업 갈래", laneSwitch), st = D.state && D.state.data;
  const lanes = (st && st.lanes) || [], phases = (st && st.phases) || [], prs = (D.prs && D.prs.prs) || [];
  const by = pref("research.group", "status") === "phase" ? "phase" : "status";
  const dropped = ((D.state && D.state.warnings) || []).filter(w => /^lanes\[/.test(w));
  const noPrs = !!((FAILED.prs && !D.prs && !serverLost()) || (D.prs && D.prs.error)), left = lanes.filter(l => l.status !== "done").length;
  p.count(lanes.length ? `${left}개 남음${D.prs || FAILED.prs ? "" : " · PR 상태를 불러오는 중"}` : "");
  $("lanes").querySelector(".seg").hidden = !lanes.length;
  const missing = stateMissing(), why = (D.state && D.state.errors) || [];
  researchDraw("lanes", p.body, [missing, why, st ? [lanes, phases] : null, prs, by, dropped, noPrs, quietKey("state")], () => [
    quiet("state"),
    !st ? (!D.state ? null : missing ? emptyState("아직 작업 갈래가 없습니다", "작업을 맡은 에이전트가 진행 기록에 적으면 갈래마다 상태와 다음 할 일을 보여 줍니다.")
      : quietNote(`진행 기록 파일을 읽지 못해 작업 갈래를 알 수 없습니다. ${/not found/.test(why[0] || "") ? "있던 파일이 없어졌습니다." : "파일을 에이전트가 다시 써야 합니다."}`, { lost: true, title: why.join("\n") || null })) : [
      leftOut("state", { only: w => /^lanes\[/.test(w) }),
      noPrs && lanes.length ? quietNote("PR 목록을 불러오지 못했습니다. PR 상태가 비었거나 오래됐을 수 있습니다.", { id: "rs-noprs" }) : null,
      lanes.length ? [by === "status" ? laneMap(lanes, phases) : null, laneGroups(lanes, by, phases).map(g => laneGroup(g, by, prs))]
        : emptyState("작업 갈래가 없습니다", "에이전트가 일을 시작하면 갈래마다 상태와 다음 할 일을 보여 줍니다.")]]);
}
command({ id: "research.group", label: "작업 갈래 묶는 기준 바꾸기", view: "research", run: () => {
  const b = $("lanes").querySelector('.seg [aria-checked="false"]');
  if (b) b.click();
} });
