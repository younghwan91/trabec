// trabec research dashboard: 개요: what needs the reader, what is broken, what runs, how the newest
// designs turned out.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- drawing: a part is redrawn only when what it shows changed ------------------------------------
// ovDraw(id, model, build): `model` is plain data, everything the part shows; build(model) returns
// its nodes. The 30 s refresh with the same data touches nothing, so focus, open details and loaded
// pictures stay. When it does redraw, the control with the same data-f gets the focus back; when that is
// gone (a question answered elsewhere), the one that stands in its place.
const OV_DRAWN = {};  // id -> {sig, first}: `first` is gone once guarded() wrote its own message
function ovDraw(id, model, build) {
  const el = $(id), sig = JSON.stringify(model), was = OV_DRAWN[id];
  if (was && was.sig === sig && was.first && was.first === el.firstChild) return;
  keepFocus(el, () => fill(el, build(model)), near => near || $("view-title"));
  OV_DRAWN[id] = { sig, first: el.firstChild };
}
// A part's title is the way to its view.
function ovTitle(text, view) {
  return h("h2", { class: "sec-title ov-h" }, h("button", { type: "button", "data-f": "h:" + view + ":" + text, onclick: () => goTo(view) }, text, chevron()));
}

// ---- 지금 상황: 고장 (bad) and 주의 (warn), judged on the page ----------------------------------
// What each endpoint holds, with its object particle, and the view that shows it.
const OV_SOURCE = {
  state: ["진행 기록을", "research"], runs: ["실행 기록을", "runs"], spend: ["지출 기록을", "spend"], verdicts: ["판정 기록을", "research"],
  media: ["그림 목록을", "gallery"], prs: ["PR 목록을", "research"], scenes: ["장면 목록을", "inbox"],
};
// In place of a figure: "wait" while its source has not answered, "away" with the whole server lost
// (told once, in the headline), else the line that says what failed: no answer came, or the answer holds no
// figure. ovNone(m, k) draws it.
const ovMissing = k => !D[k] && !FAILED[k] ? "wait" : !D[k] && serverLost() ? "away" : `${OV_SOURCE[k][0]} ${D[k] ? "읽지" : "불러오지"} 못했습니다.`;
const ovNone = (m, k) => m === "wait" ? waitLine(k) : m === "away" ? quiet(k) : quietNote(m, { lost: true });
// What the page cannot say while the source has given nothing at all.
const OV_LACK = {
  state: "기다리는 질문, 진행률, 막힌 갈래를 알 수 없습니다.", runs: "실행 목록이 비어 있습니다.", spend: "얼마를 썼는지 알 수 없습니다.", verdicts: "연구 질문의 판정을 알 수 없습니다.",
  media: "그림과 영상이 나오지 않습니다.", prs: "작업 갈래에 PR 상태가 나오지 않습니다.", scenes: "확인할 장면이 몇 건인지 알 수 없습니다.",
};
// Lines "<path>: <why>" (`where, field: why` for a part of a file) -> how many files they name, and the names of
// the first ones, each as nameOf(path) gives it.
function ovFiles(lines, nameOf) {
  const paths = [...new Set(lines.map(l => l.split(": ")[0].split(", ")[0]))], names = [...new Set(paths.map(nameOf))];
  return { n: paths.length, names: names.slice(0, 2).join(", ") + (names.length > 2 ? " 등" : "") };
}
const ovFileName = path => path.slice(path.lastIndexOf("/") + 1), ovFolderName = path => (path.split("/").at(-2) || path).replace(/-\d{8}T\d{6}Z$/, "");
// What a source could not read of its files: one fault per source, in what the page now lacks. The paths and the
// parser's words are the tooltip's; the view the row leads to names each file.
function ovUnread() {
  const out = [], put = (k, lines, cost, say) => {
    if (lines && lines.length) out.push({ level: "bad", cost, view: OV_SOURCE[k][1], raw: lines.join("\n"), ...say(lines) });
  };
  put("spend", D.spend && D.spend.errors, 1, l => ({ title: `지출 기록 ${l.length}건을 읽지 못했습니다`, sub: "지출 합계가 실제보다 적을 수 있습니다." }));
  put("runs", D.runs && D.runs.errors, 2, l => { const f = ovFiles(l, ovFolderName);
    return { title: `실행 기록 ${f.n}건을 읽지 못했습니다`, sub: `목록에 없거나 일부가 비어 있습니다: ${f.names}` }; });
  put("verdicts", D.verdicts && D.verdicts.errors, 2, l => ({ title: `판정 기록 ${l.length}건을 읽지 못했습니다`, sub: "이 결과는 판정에 들어 있지 않습니다." }));
  put("media", D.media && D.media.errors, 2, l => { const f = ovFiles(l, ovFileName);
    return { title: `그림이나 영상 ${f.n}건을 읽지 못했습니다`, sub: `그림·영상에 나오지 않습니다: ${f.names}` }; });
  put("scenes", D.scenes && D.scenes.warnings, 3, l => { const f = ovFiles(l, ovFileName);
    return { title: `장면 파일 ${f.n}건을 읽지 못했습니다`, sub: `확인할 장면이 더 있을 수 있습니다: ${f.names}`, scenes: true }; });
  return out;
}
// What the progress record lost of its items, one line per kind.
const OV_STATE_PARTS = [
  [/^decisions_pending\[\d+\] dropped/, n => `질문 ${n}건을 읽지 못했습니다`, "정할 것이 더 있을 수 있습니다. 에이전트에게 확인하세요.", { view: "inbox" }],
  [/^decisions_pending\[/, n => `질문 ${n}건에 빠진 내용이 있습니다`, "읽을 수 있는 내용만 보여 줍니다.", { view: "inbox" }],
  [/^lanes\[/, n => `작업 갈래 ${n}건을 뺐습니다`, "형식이 맞지 않아 연구 화면에 나오지 않습니다. 막힌 갈래일 수 있습니다.", { view: "research", line: "first" }],
  [/^phases\[/, n => `연구 단계 ${n}건을 뺐습니다`, "형식이 맞지 않아 진행에 나오지 않습니다.", { view: "research" }],
  [/^/, () => "진행률이나 기록 시각을 읽지 못했습니다", "잘못 적힌 값은 비워 두었습니다.", { view: "research" }],
];
function ovStateParts(warnings) {
  const by = new Map();
  for (const w of warnings) { const i = OV_STATE_PARTS.findIndex(p => p[0].test(w)); by.set(i, [...(by.get(i) || []), w]); }
  return [...by].sort((a, b) => a[0] - b[0]).map(([i, ws]) => { const [, title, sub, more] = OV_STATE_PARTS[i];
    return { level: "warn", cost: 3, title: title(ws.length), sub, raw: ws.join("\n"), ...more }; });
}
// No progress record has been written yet: a first day, not a fault (state.py `missing`).
const stateMissing = () => !!(D.state && D.state.missing && !D.state.data);
// Every fault and caution, 고장 first; in each the ones that cost the reader most: `cost` 0 money over a cap,
// 1 money unknown, 2 a result, 3 a record.
function problems() {
  const out = [], lost = serverLost();  // {level, cost, title, sub, at, view, raw, line, scenes, run, lane, find}: `view` shows more, `raw` is for the tooltip; `line`: ovLine
  // no endpoint gives data: one lost server, one fault, since the last answer (the rail counts these)
  if (lost) out.push({ level: "bad", cost: 0, title: lostText(lost).replace(/\.$/, ""), sub: `${serverAdvice(lost)} ${RETRY_KO}`,
    at: lastOk ? new Date(lastOk).toISOString() : null, view: "overview", server: true });
  else for (const k of ENDPOINTS) if (FAILED[k]) out.push({ level: k === "prs" ? "warn" : "bad", cost: { spend: 1, runs: 2, verdicts: 2, media: 2 }[k] || 3, title: `${OV_SOURCE[k][0]} 불러오지 못했습니다`,
    sub: `${D[k] ? "마지막으로 받은 내용을 보여 줍니다." : OV_LACK[k]} ${RETRY_KO}`, raw: `/api/${k}: ${FAILED[k]}`, view: OV_SOURCE[k][1], line: k === "prs" ? "last" : null });
  if (D.state && D.state.ok === false && !stateMissing()) out.push({ level: "bad", cost: 3, title: `진행 기록 파일${/not found/.test((D.state.errors || [])[0]) ? "이 없어졌습니다" : "을 읽지 못했습니다"}`,
    sub: OV_LACK.state, raw: [D.state.source, ...(D.state.errors || [])].filter(Boolean).join("\n"), view: "inbox" });
  out.push(...ovUnread(), ...ovStateParts((D.state && D.state.warnings) || []));
  const skipped = (D.runs && D.runs.warnings) || [];
  if (skipped.length) out.push({ level: "warn", cost: 3, title: `실행 파일 ${skipped.length}건을 건너뛰었습니다`, sub: "읽기로 한 폴더 밖을 가리킵니다.", raw: skipped.join("\n"), view: "runs" });
  if (D.state && D.state.data) {
    const sd = D.state.data, ahead = [sd.updated_at, ...(sd.lanes || []).map(l => l.updated_at)].filter(t => t && isFuture(t));
    if (ahead.length) out.push({ level: "warn", cost: 3, title: "진행 기록의 시각이 미래입니다", view: "research", sub: `시각 ${ahead.length}개의 시간대를 확인하세요. KST를 UTC로 적었을 수 있습니다.` });
    if (isStale(sd.updated_at)) out.push({ level: "warn", cost: 3, title: `진행 기록이 ${STALE_H}시간 넘게 그대로입니다`, sub: "작업이 멈췄을 수 있습니다.", at: sd.updated_at, view: "research" });
    out.push(...laneProblems(sd.lanes || []));
  }
  if (D.spend && D.spend.ledger && D.spend.ledger.error && !D.spend.ledger.missing) out.push({ level: "warn", cost: 1, title: /^ledger gone/.test(D.spend.ledger.error) ? "지출 원장 파일이 없어졌습니다" : "지출 원장의 머리말을 읽지 못했습니다", sub: "원장에 적힌 합계와 견줄 수 없습니다.", raw: D.spend.ledger.error, view: "spend" });
  if (D.prs && D.prs.error) out.push({ level: "warn", cost: 3, title: "PR 목록을 불러오지 못했습니다", sub: OV_LACK.prs, raw: D.prs.error, view: "research", line: "last" });
  if (D.spend && D.spend.total) {
    const t = spendTotal();
    if (isNum(t.used) && isNum(t.cap) && t.used > t.cap) out.push({ level: "bad", cost: 0, title: "총예산을 넘었습니다", sub: `${fmtUsd(t.used)} / ${fmtUsd(t.cap)} USD`, view: "spend" });
    for (const p of phaseRows()) {
      const r = ratio(p.used, p.cap);
      if (r != null && r >= 80) out.push({ level: r > 100 ? "bad" : "warn", cost: 0, title: `${p.phase} 지출이 상한의 ${fmtPercent(r)}입니다`, sub: ovCapWords(p), view: "spend" });
    }
  }
  out.push(...runProblems((D.runs && D.runs.runs) || [], Date.now()));
  const rank = p => (p.level === "bad" ? 0 : 10) + p.cost;
  return out.sort((a, b) => rank(a) - rank(b));
}
// A phase's spending beside its cap. When the ledger names another cap the row says so, as 지출 does:
// the reader has to settle which one holds.
function ovCapWords(p) {
  const other = isNum(p.ledgerCap) && Math.abs(p.ledgerCap - p.cap) >= 0.005;
  return `${fmtUsd(p.used)} / ${fmtUsd(p.cap)} USD${p.estimate ? " (추정)" : ""}${other ? ` · 원장에는 상한이 ${fmtUsd(p.ledgerCap)} USD로 적혀 있습니다` : ""}`;
}
// The lanes that are blocked, one 주의 row: a single one with what comes next, several with their names.
function laneProblems(lanes) {
  const stuck = lanes.filter(l => l.status === "blocked").sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)), [l] = stuck, n = stuck.length;
  if (!n) return [];
  return [{ level: "warn", cost: 2, title: n > 1 ? `작업 갈래 ${n}개가 막혔습니다` : "작업 갈래가 막혔습니다",
    sub: n > 1 ? stuck.map(x => `${x.id} ${x.name}`).join(", ") : [`${l.id} ${l.name}`, l.next && `다음: ${l.next}`].filter(Boolean).join(" · "), at: l.updated_at, view: "research", lane: l.id }];
}
// The 주의 lines of the last 24 hours' research runs: a refused, failed or aborted run. Failed tests are no news of a
// design: all of them are one row after the others. Editor runs are the owner's own experiments, never research health
// (they show in their own group instead).
// When a run was: its start by the folder's stamp, else, for a local run, when its last record was written.
const ovRunAt = r => r.started_at || r.ended_at || r.written_at || null;
function runProblems(rs, now) {
  const out = [], tests = [];
  for (const r of runGroups(rs).research) {
    const at = ovRunAt(r), title = { refused: "FEM 확인에서 0/1 설계가 거부되었습니다", failed: "실행이 실패했습니다", aborted: "실행이 중단되었습니다" }[runVerdict(r)];
    if (!title || !at || now - Date.parse(at) > DAY) continue;
    (r.kind === "tests" ? tests : out).push({ level: "warn", cost: 2, title, sub: [runTitle(r), runWhy(r)].filter(Boolean).join(" · "),
      raw: [r.out_dir, r.refused || r.error_tail].filter(Boolean).join("\n"), at, view: "runs", run: r.id });
  }
  if (tests.length < 2) return [...out, ...tests];
  const newest = tests.reduce((a, t) => Date.parse(t.at) > Date.parse(a.at) ? t : a), ids = new Set(tests.map(t => t.run));
  return [...out, { level: "warn", cost: 2, title: `테스트 실행이 ${tests.length}회 실패했습니다`, sub: ["지난 24시간", runsWhy(rs.filter(r => ids.has(r.id)))].filter(Boolean).join(" · "),
    at: newest.at, view: "runs", find: "테스트 실패" }];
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
// How sure the counts of what waits are: a source that gave nothing, or whose record cannot be read, makes its
// count unknown; one that left items out makes it a least; "wait": it has not answered yet.
function waitsKnown() {
  const st = D.state, warned = re => ((st && st.warnings) || []).some(w => re.test(w)), n = ((D.scenes && D.scenes.warnings) || []).length;
  const asks = !st ? (FAILED.state ? "unknown" : "wait") : st.data ? (warned(/^decisions_pending\[\d+\] dropped/) ? "least" : "ok") : stateMissing() ? "yet" : "unknown";
  return { asks, scenes: !D.scenes ? (FAILED.scenes ? "unknown" : "wait") : n ? "least" : "ok" };
}
// "3건", "적어도 3건"; a least of none is no number at all.
const countWords = (n, sure) => sure === "unknown" || (sure === "least" && !n) ? "알 수 없음" : `${sure === "least" ? "적어도 " : ""}${n}건`;
// What waits for the reader: each question, then the scenes to confirm as one row (dozens are one
// sitting's work), the changed ones named first. The two are counted apart; `sure` is waitsKnown()'s answer.
// A row's `ask` or `scenes` says where in 내가 정할 것 it leads.
function ovWaits(decisions, scenes, sure = { asks: decisions ? "ok" : "unknown", scenes: "ok" }) {
  const ds = decisions || [], room = OV_ROWS - (scenes.length ? 1 : 0);
  const shown = ds.length > room ? ds.slice(0, room - 1) : ds, rest = ds.length - shown.length;
  const rows = shown.map(d => ({ tag: "질문", ask: d.id, title: askTitle(d), sub: d.options && d.options.length ? d.options.join(" / ") : d.detail || "", at: d.since || null }));
  if (rest) rows.push({ tag: "질문", ask: ds[shown.length].id, title: `질문이 ${rest}건 더 있습니다`, sub: ds.slice(shown.length).map(askTitle).join(" / "), at: null });
  if (scenes.length) {
    const late = scenes.filter(s => s.state === "stale"), names = [...new Set([...late, ...scenes].map(s => s.name))];
    const list = names.slice(0, 4).join(", ") + (names.length > 4 ? " 등" : "");
    rows.push({ tag: "장면", scenes: true, title: scenes.length > 1 ? `장면 ${scenes.length}건의 조건을 확인해 주세요` : `${names[0]} 장면의 조건을 확인해 주세요`,
      sub: late.length ? `확인 기록과 맞지 않는 장면 ${late.length}건: ${[...new Set(late.map(s => s.name))].join(", ")}` : scenes.length > 1 ? list : scenes[0].said || "", at: null });
  }
  return { asks: ds.length, scenes: scenes.length, sure, rows };
}
// The sentence, as [text, look] pieces; `health` is healthHead's answer. The questions lead: the scenes
// are dozens at any time, and one number for both would hide a new question.
// `late`: a source has not answered yet, so that no fault is known is no news.
function ovSentence({ asks, scenes, sure }, health, late = false) {
  const w = sure.asks === "wait" ? "질문 확인 중" : asks || sure.asks === "unknown" || sure.asks === "least" ? `질문 ${countWords(asks, sure.asks)}` : sure.asks === "yet" ? "아직 질문 없음" : "질문 없음";
  if (sure.asks === "ok" && sure.scenes === "ok" && !asks && !scenes && health[0] === "ok" && !late) return [["정할 것도 고장도 없습니다", null]];
  return [[w + ", ", null], ...(sure.scenes === "wait" ? [["장면 확인 중, ", "soft"]] : scenes || sure.scenes !== "ok" ? [[`확인할 장면 ${countWords(scenes, sure.scenes)}, `, "soft"]] : []),
    late && health[0] !== "bad" ? ["고장 확인 중", null] : [health[2], health[0] === "bad" ? "bad" : null]];
}
// The sentence needs every source but the PR list (주의 at most). On opening it waits this long for all of them, so
// that its words do not change under the reader; then it says what it has.
const OV_FIRST_MS = 1000;
const ovLate = k => !D[k] && !FAILED[k];
// The notes above 작업 갈래 in 연구 (research.js): the dropped lanes' first, the pull requests' last. The page
// goes to that note, or to the panel when it holds none.
function ovLine(which) {
  const el = (which === "last" ? $("rs-noprs") : document.querySelector("#lanes .rs-body > .quiet")) || $("lanes");
  el.tabIndex = -1;
  el.scrollIntoView({ block: "center" });
  el.focus({ preventScroll: true });
}
// A lane's own row in 작업 갈래 (research.js), which is drawn whether or not its view is shown.
function ovLane(id) {
  const el = $("lane-" + id) || $("lanes");
  if (el.tabIndex < 0) el.tabIndex = -1;
  el.scrollIntoView({ block: "center" });
  el.focus({ preventScroll: true });
}
// A row leads to the thing it names: its run, its question, the scenes, else the view that shows it.
function ovOpen(r) {
  const run = r.run && ((D.runs && D.runs.runs) || []).find(x => x.id === r.run);
  if (run) { openRun(run); return; }
  if (r.find) { runsFind(r.find); return; }
  goTo(r.view || "inbox");
  if (r.lane) ovLane(r.lane); else if (r.line) ovLine(r.line); else if (r.scenes) inboxScenes(); else if (r.ask) inboxAsk(r.ask);
}
function ovRow(r, kind) {
  return h("li", null, h("button", { type: "button", class: "ov-row opens", "data-f": `${kind}:${r.scenes ? "scenes" : r.ask ?? r.run ?? r.lane ?? r.find ?? [r.title, r.sub]}`, title: r.raw || null, onclick: () => ovOpen(r) },
    mark(r.tag || (r.level === "bad" ? "고장" : "주의"), r.level || "ask", { solid: true, "aria-hidden": r.scenes ? "true" : null }),
    h("span", { class: "ov-what" }, h("b", null, unparted(r.title)), r.sub ? h("span", { class: "sub", title: r.raw ? null : r.sub }, unparted(r.sub)) : null),
    r.at ? h("span", { class: "ov-at num" }, when(r.at)) : null, chevron()));
}
function ovFold(key, rows, kind) {
  const bad = rows.slice(OV_ROWS).filter(r => r.level === "bad").length;  // a fault is never folded away unsaid
  const d = h("details", { class: "more", "data-k": key }, h("summary", { "data-f": key }, `${rows.length - OV_ROWS}건 더 보기`, bad ? h("b", { class: "ov-more-bad" }, `고장 ${bad}건 포함`) : null),
    h("ul", { class: "plist" }, rows.slice(OV_ROWS).map(r => ovRow(r, kind))));
  d.open = OPEN.has(key);
  return d;
}
function ovLegend() {
  const d = h("details", { class: "more ov-legend", "data-k": "ov-legend" }, h("summary", { "data-f": "ov-legend" }, "고장과 주의의 기준"),
    h("p", null, h("b", null, "고장"), " 서버 응답 없음, 불러오거나 읽지 못한 기록, 총예산이나 단계 상한 초과"),
    h("p", null, h("b", null, "주의"), ` 24시간 안에 실패했거나 FEM 확인에서 거부된 실행(실패한 테스트는 모아서 1건), 막힌 작업 갈래, 상한의 80% 이상을 쓴 단계, 일부 항목을 건너뛴 기록, ${STALE_H}시간 넘게 멈춘 진행 기록`));
  d.open = OPEN.has("ov-legend");
  return d;
}
function renderHealth() {
  const late = ENDPOINTS.filter(k => k !== "prs" && ovLate(k));
  if (late.length && !OV_DRAWN.health && Date.now() - SHELL_T0 < OV_FIRST_MS) return;  // index.html's own lines stand there
  const ps = problems(), down = ps.find(p => p.server) || null;
  const bad = ps.filter(p => p.level === "bad"), warn = ps.filter(p => p.level === "warn");
  const waits = ovWaits(D.state && D.state.data ? D.state.data.decisions_pending || [] : null, pendingScenes(), waitsKnown());
  for (const d of (D.state && D.state.data && D.state.data.decisions_pending) || []) {  // still waiting, still counted
    const m = inboxCopied(d), row = m && waits.rows.find(r => r.ask === d.id && r.title === askTitle(d));
    if (row) row.sub = `답을 복사했습니다: ${m.option}`;
  }
  $("view-overview").classList.toggle("nothing", !!down && !ENDPOINTS.some(k => D[k]));  // the headline says it for every part
  ovDraw("health", { down, waits, ps: bad.concat(warn).filter(p => !p.server), head: healthHead(bad.length, warn.length),
    late: late.length > 0 }, m => [
    h("h2", { class: "headline big ov-head" }, m.down ? h("span", { class: "bad" }, m.down.title)
      : ovSentence(m.waits, m.head, m.late).map(([t, st]) => h("span", { class: st }, t))),
    m.down ? h("p", { class: "ov-lead" }, m.down.sub, m.down.at ? [" 아래는 ", when(m.down.at), "에 받은 내용입니다."] : null) : null,
    m.down ? againBox("다시 연결", null, { "data-f": "again" }) : null,
    m.waits.rows.length || m.ps.length ? h("div", { class: "ov-lists" },
      m.waits.rows.length ? h("ul", { class: "ov-waits", "aria-label": "정할 것" }, m.waits.rows.map(r => ovRow(r, "wait"))) : null,
      m.ps.length ? h("div", null, h("ul", { class: "plist", "aria-label": "고장과 주의" }, m.ps.slice(0, OV_ROWS).map(r => ovRow(r, "health"))),
        m.ps.length > OV_ROWS ? ovFold("health", m.ps, "health") : null, ovLegend()) : null) : null]);
}

// ---- 새 설계: the newest runs' own pictures, and the other runs ----------------------------------------
const OV_DESIGNS = 3, OV_RUNS = 5;
const OV_TILELIST = h("ul"), OV_RUNROWS = h("ul");  // they stay, and in them every tile (ovTile) and every row (keptRows, runs.js) whose run is the same
// The new designs until their list is here: as many plates, and the line that waits where their words will stand,
// so that what lies under them has its place.
const ovPlates = () => [h("ul", { class: "ov-coming", "aria-hidden": "true" }, Array.from({ length: OV_DESIGNS }, () => h("li", null, h("span", { class: "ov-pic skel" })))), waitLine("media")];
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
// The latest runs: neighbouring tests are one row, as in 실행 (runsFold), and so are other neighbours with the same title
// and outcome, with their count and their folders. -> [{key, r: the run that gives the mark, n, dirs, tests: foldTold()'s words}]
function ovRunRows(runs) {
  const out = [];
  for (const g of runsFold(runs)) {
    if (g.tests && g.runs.length > 1) {
      const { title, note, worst } = foldTold(g.runs);
      out.push({ key: g.key, r: worst, n: g.runs.length, dirs: [], tests: { title, note, newest: g.runs[0] } });
    } else for (const r of g.runs) {
      const key = [runTitle(r), ...runStates(r), runChip(r), r.verification, ...NOT_RESULT_FLAGS.map(k => !!r[k])].join("|"), last = out[out.length - 1];
      const dir = runName({ ...r, batch_cases: 1 });
      if (last && last.key === key) { last.n++; if (!last.dirs.includes(dir)) last.dirs.push(dir); }
      else out.push({ key, r, n: 1, dirs: [dir] });
    }
  }
  return out.slice(0, OV_RUNS);
}
// ---- the part in a render ----------------------------------------------------------------------------
// A render is a matplotlib figure: the part in blue on grey axes, drawn twice side by side when it is
// about 2:1. The tile shows the part, cut out of the left view: ovCrop finds it by its colour.
// px: RGBA of a w x h copy; view: how much of the width to look at; aspect: the plate's, width / height.
// -> {box: the cut {x, y, w, h}, clip: the sides {l, t, r, b} of the picture to hide so that no axis
// number shows, whole or cut}, all in the copy's pixels; null when no part is found (the picture stays whole).
function ovCrop(px, w, h, view, aspect) {
  const x1 = Math.round(w * view), P = { l: w, t: h, r: -1, b: -1 };
  let n = 0;
  for (let y = 0; y < h; y++) for (let x = 0, i = 4 * y * w; x < x1; x++, i += 4) {
    if (px[i + 3] <= 128 || Math.max(px[i], px[i + 1], px[i + 2]) - Math.min(px[i], px[i + 1], px[i + 2]) < 50) continue;
    n++;
    if (x < P.l) P.l = x; if (x > P.r) P.r = x; if (y < P.t) P.t = y; if (y > P.b) P.b = y;
  }
  if (n < w * h * 0.0005) return null;
  const pw = P.r - P.l + 1, ph = P.b - P.t + 1, pad = 0.07 * Math.max(pw, ph);
  const bw = Math.max(pw + 2 * pad, (ph + 2 * pad) * aspect), bh = bw / aspect;
  const box = { x: P.l + pw / 2 - bw / 2, y: P.t + ph / 2 - bh / 2, w: bw, h: bh };
  // how far each side may reach beyond the part before it meets a number. One straight beside the part
  // can only be hidden from its own side; one in a corner from the side that loses less.
  const far = { l: P.l, t: P.t, r: x1 - 1 - P.r, b: h - 1 - P.b };
  const room = { l: P.l - box.x, t: P.t - box.y, r: box.x + bw - P.r, b: box.y + bh - P.b };
  const seen = ovNumbers(px, w, h, x1).filter(t => t.r >= box.x && t.l <= box.x + bw && t.b >= box.y && t.t <= box.y + bh)
    .map(t => { const d = { l: P.l - t.r, t: P.t - t.b, r: t.l - P.r, b: t.t - P.b }; return [d, Object.keys(d).filter(k => d[k] > 0)]; })
    .filter(([, out]) => out.length).sort((a, b) => a[1].length - b[1].length);
  for (const [d, out] of seen) {
    if (out.some(k => d[k] > far[k])) continue;  // hidden already
    const side = out.reduce((a, k) => room[k] - d[k] < room[a] - d[a] ? k : a);
    far[side] = Math.max(0, d[side] - 1 - Math.ceil(w / 400));  // with its soft edge
  }
  return { box, clip: { l: P.l - far.l, t: P.t - far.t, r: w - 1 - P.r - far.r, b: h - 1 - P.b - far.b } };
}
// The boxes {l, t, r, b} of the small dark grey shapes: the figures and letters of the axes. The axis
// lines are dark too, but long, and may show.
function ovNumbers(px, w, h, x1) {
  const dark = new Uint8Array(w * h), out = [], long = w * 0.05;
  for (let y = 0; y < h; y++) for (let x = 0; x < x1; x++) {
    const i = 4 * (y * w + x), max = Math.max(px[i], px[i + 1], px[i + 2]);
    if (px[i + 3] > 128 && max < 170 && max - Math.min(px[i], px[i + 1], px[i + 2]) < 40) dark[y * w + x] = 1;
  }
  for (let s = 0; s < dark.length; s++) {
    if (!dark[s]) continue;
    const t = { l: w, t: h, r: 0, b: 0 }, todo = [s];
    dark[s] = 0;
    while (todo.length) {
      const k = todo.pop(), x = k % w, y = (k - x) / w;
      t.l = Math.min(t.l, x); t.r = Math.max(t.r, x); t.t = Math.min(t.t, y); t.b = Math.max(t.b, y);
      for (let v = Math.max(0, y - 1); v <= Math.min(h - 1, y + 1); v++) for (let u = Math.max(0, x - 1); u <= Math.min(w - 1, x + 1); u++)
        if (dark[v * w + u]) { dark[v * w + u] = 0; todo.push(v * w + u); }
    }
    if (Math.max(t.r - t.l, t.b - t.t) < long && t.b - t.t + t.r - t.l > 1) out.push(t);
  }
  return out;
}
const OV_PLATE = 4 / 3, OV_CUTS = new Map();  // picture and its time -> the styles of its cut, or null
function ovCut(img) {
  const W = img.naturalWidth, H = img.naturalHeight, r = W / H, w = Math.min(1500, W), hh = Math.round(w / r);
  let c = null;
  try {
    const cv = h("canvas", { width: w, height: hh }), g = cv.getContext("2d", { willReadFrequently: true });
    g.drawImage(img, 0, 0, w, hh);
    c = ovCrop(g.getImageData(0, 0, w, hh).data, w, hh, r >= 1.8 && r <= 2.05 ? 0.5 : 1, OV_PLATE);
  } catch (e) { /* unreadable: the whole picture */ }
  if (!c) return null;
  const pc = (v, of) => (v / of * 100).toFixed(2) + "%", { box, clip } = c;
  return { width: pc(w, box.w), left: pc(-box.x, box.w), top: pc(-box.y, box.h), clipPath: `inset(${pc(clip.t, hh)} ${pc(clip.r, w)} ${pc(clip.b, hh)} ${pc(clip.l, w)})` };
}
function ovPicture(url, m) {
  const key = url + "|" + m.file_mtime;
  return galleryPlate(m, { eager: true, onload: img => {  // media.js: a picture that does not come says so and is asked for again
    if (!OV_CUTS.has(key)) OV_CUTS.set(key, ovCut(img));
    const cut = OV_CUTS.get(key);
    if (cut) { Object.assign(img.style, cut); img.parentElement.classList.add("cut"); }
    img.classList.add("in");
  } });
}
// A design leads to its 3D view, else to its run, else to the picture in 그림·영상.
function ovShow(m, run, d3) {
  if (d3) { open3d(run); return; }
  if (run) { openRun(run); return; }
  const found = galleryFind(m.id, true);
  goTo("gallery");
  if (found) openLb(found.entry, found.list);
}
// A tile stays as it is while its picture and its run do; a picture written again comes with its new words (media.js).
const OV_TILES = new Map();
function ovTile(d) {
  const key = galleryKey(d.m), sig = JSON.stringify([d.m, d.run, !!D.runs]), old = OV_TILES.get(key);
  if (old && old.sig === sig) return old.el;
  const now = { sig, el: ovTileMade(d) };
  OV_TILES.set(key, now);
  if (!old || !old.el.isConnected) return now.el;
  const { el } = now, was = now.el = old.el;
  gallerySwap(was, el, () => { now.el = el; });
  return now.el;
}
// ovTile keeps the nodes, and a new picture takes its place there by itself: the list only sets them in order.
function ovTiles(designs) {
  const nodes = designs.map(ovTile);
  for (const n of [...OV_TILELIST.children]) if (!nodes.includes(n)) n.remove();
  nodes.forEach((n, i) => { if (OV_TILELIST.children[i] !== n) OV_TILELIST.insertBefore(n, OV_TILELIST.children[i] || null); });
  return OV_TILELIST;
}
// The figure of a design and, where runs of its name differ in it, the volume its J0 was filled with (rule 65).
function ovFacts(run) {
  if (!run || !isNum(run.j_ratio)) return [];
  const vol = runVolumeTold(run);
  return [h("span", { title: ofDesign(run) ? `${jWhat(run)}입니다. ${J0_TITLE}` : STEP_TITLE }, `J/J0\u00a0${run.j_ratio.toFixed(3)}${ofDesign(run) ? "" : " (마지막 반복)"}`), vol ? h("span", null, vol) : null].filter(Boolean);
}
function ovTileMade({ m, run }) {
  const url = mediaUrl(m.url), d3 = run && mediaUrl(run.design.url) && !run.design.too_large;
  return h("li", null, h("button", { type: "button", class: "ov-tile opens", "data-f": "tile:" + galleryKey(m), title: `${m.root}/${m.path}`, onclick: () => ovShow(m, run, d3) },
    h("span", { class: "ov-pic pic" }, url ? ovPicture(url, m) : null),
    h("span", { class: "ov-chips" }, window.trabecVer.chipFor(m, true), m.editor || (run && run.editor) ? h("span", { class: "vbadge ed", title: EDITOR_TITLE }, "편집기") : null,
      run ? flagBadges(run) : null, h("span", { class: "ov-open" }, d3 ? sign3d() : run ? "실행 기록" : [glyph("gallery", true), "그림"])),
    run ? runLabel(run) : D.runs ? h("span", { class: "run-id" }, h("b", null, ovDir(m.path).replace(/\/$/, "").split("/").pop() || "설계")) : galleryFolder(ovDir(m.path).replace(/\/$/, "")),
    h("span", { class: "ov-meta num" }, ovFacts(run).map(f => [f, " "]), h("span", null, when(m.file_mtime)))));
}
function ovRunRow({ key, r, n, dirs, tests }) {
  if (tests) return h("li", null, h("button", { type: "button", class: "ov-runrow opens", "data-f": "run:" + key, onclick: () => runsFind("테스트") },
    runMarkPair(r, true)[0], h("span", { class: "ov-run" }, h("span", { class: "run-id" }, h("b", null, tests.title), tests.note ? h("span", { class: "dir num" }, tests.note) : null)),
    h("span", { class: "ov-at num" }, runWhen(tests.newest)), chevron()));
  const [state, chip] = runMarkPair(r, true);
  return h("li", null, h("button", { type: "button", class: "ov-runrow opens", "data-f": "run:" + r.id, onclick: () => openRun(r) },
    state,
    h("span", { class: "ov-run" }, n > 1 ? [ovRunsLabel(r, dirs), h("span", { class: "muted num" }, `${n}회`)] : runLabel(r), flagBadges(r), chip),
    h("span", { class: "ov-at num" }, runWhen(r)), chevron()));
}
// Several runs under one name: a folder is named only when it is that of all.
const ovRunsLabel = (r, dirs) => h("span", { class: "run-id", title: [runTitle(r), ...dirs].join("\n") }, h("b", null, runTitle(r)), dirs.length === 1 ? h("span", { class: "dir" }, dirs[0]) : null);
function ovKept(el, all, key, build, ...more) {
  keptRows(el, all.map(x => ({ key: key(x), sig: JSON.stringify([x, x.run && runVolumeTold(x.run), x.r && runVolumeTold(x.r), more]), build: () => build(x) })));
  return el;
}
function renderHome() {
  const all = D.runs && Array.isArray(D.runs.runs) ? D.runs.runs : null, designs = ovDesigns(D.media, all);
  const shown = new Set(designs.flatMap(d => d.ids)), rs = all ? runGroups(all).research : null;
  const wait = ovMissing("media") === "wait";
  const others = rs ? ovRunRows(rs.filter(r => !shown.has(r.id))).slice(0, wait ? OV_DESIGNS : OV_RUNS) : [];  // beside the plates, no more than they leave room for
  ovDraw("home", { designs, others, media: D.media ? "" : ovMissing("media"), runs: rs ? "" : ovMissing("runs") }, m => [
    h("div", { class: "ov-designs" }, ovTitle("새 설계", "gallery"),
      m.designs.length ? [ovTiles(m.designs), m.runs && m.runs !== "wait" ? emptySmall("h와 [3D]는 실행 기록을 불러오면 나옵니다.") : null]
        : m.media ? m.media === "wait" ? ovPlates() : ovNone(m.media, "media") : emptySmall("아직 설계 그림이 없습니다. 최적화 실행이 끝나면 그 모양이 여기에 나옵니다.")),
    h("div", { class: "ov-runs" }, ovTitle(m.designs.length ? "그 밖의 실행" : "최근 실행", "runs"),
      m.others.length ? ovKept(OV_RUNROWS, m.others, o => o.tests ? o.key : o.r.id, ovRunRow)
        : m.runs ? ovNone(m.runs, "runs") : emptySmall(m.designs.length ? "다른 실행 기록이 없습니다." : "아직 실행 기록이 없습니다."))]);
  renderFigures();
}

// ---- 진행, 지출, 판정: figures that lead to their views --------------------------------------------------
function renderProgress() {
  const st = D.state && D.state.data;
  ovDraw("progress", st ? { o: st.overall || {}, phases: st.phases || [] } : stateMissing() ? null : ovMissing("state"), m => {
    if (!m) return [ovTitle("진행", "research"), emptySmall("아직 진행 기록이 없습니다. 작업을 맡은 에이전트가 적으면 여기에 나옵니다.")];
    if (typeof m === "string") return [ovTitle("진행", "research"), ovNone(m, "state")];
    const allEst = m.o.estimate && isNum(m.o.percent) && m.phases.every(p => p.estimate);
    return [ovTitle("진행", "research"),
      h("div", { class: "headline ov-fig", title: m.o.note || null }, fmtPct(m.o.percent), h("small", null, "%", allEst ? [" ", h("span", { class: "est" }, "모두 추정")] : est(m.o.estimate && isNum(m.o.percent)))),
      h("ul", { class: "ov-phases" }, m.phases.map(p => h("li", { title: p.note || null },
        h("b", null, p.id), h("span", { class: "name", title: p.name }, p.name), bar(p.percent, null, true),
        h("span", { class: "num" }, fmtPercent(p.percent), allEst ? null : est(p.estimate && isNum(p.percent))))))];
  });
}
// problems()'s limits
const OV_OVER = { bad: "상한 초과", warn: "상한의 80% 이상" };  // the bar's colour in words
const ovLevel = r => r == null ? null : r > 100 ? "bad" : r >= 80 ? "warn" : null;
function renderFigures() {
  const t = D.spend && D.spend.total ? spendTotal() : null, vs = D.verdicts && Array.isArray(D.verdicts.verdicts) ? D.verdicts.verdicts : null;
  ovDraw("ov-spend", t ? { ...t, unknown: spendUnknown(D.spend), asOf: t.from === "원장" ? spendAsOf() : null, phases: phaseRows().filter(p => p.used > 0) } : ovMissing("spend"), m => {
    if (typeof m === "string") return [ovTitle("지출", "spend"), ovNone(m, "spend")];
    const r = ratio(m.used, m.cap), left = isNum(m.used) && isNum(m.cap) ? m.cap - m.used : null;
    if (left == null) return [ovTitle("지출", "spend"), m.unknown ? quietNote("쓴 돈을 알 수 없습니다. 지출 기록을 읽지 못했습니다.", { lost: true }) : emptySmall("아직 지출 기록이 없습니다.")];
    const guess = m.estimate && m.phases.every(p => p.estimate);  // the figure says it for its parts
    return [ovTitle("지출", "spend"),
      h("div", { class: "headline ov-fig" }, m.least ? h("small", null, "적어도 ") : null, fmtUsd(m.used), h("small", null, ` / ${fmtUsd(m.cap, 0)} USD`,
        left < 0 ? h("span", { class: "over" }, ` · ${fmtUsd(-left)} 초과`) : ` · ${m.least ? "많아야 " : ""}${fmtUsd(left)} 남음`, est(m.estimate))),
      m.asOf ? h("p", { class: "ov-asof num" }, m.asOf) : null,
      bar(r, ovLevel(r)),
      h("ul", { class: "ov-caps" }, m.phases.map(p => {
        const q = ratio(p.used, p.cap);
        return h("li", null, h("b", null, p.phase), bar(q, ovLevel(q), true), h("span", { class: "num" }, `${fmtMoney(p.used, { total: true })} / ${fmtUsd(p.cap)}`, OV_OVER[ovLevel(q)] ? h("span", { class: "sr" }, " " + OV_OVER[ovLevel(q)]) : null, est(!guess && p.estimate)));
      }))];
  });
  ovDraw("ov-verdicts", vs ? vs.map(v => [v.question, v.status, questionWord(v), questionJudged(v)]) : ovMissing("verdicts"), m => {
    if (typeof m === "string") return [ovTitle("판정", "research"), ovNone(m, "verdicts")];
    return [ovTitle("판정", "research"),
      m.length ? [h("div", { class: "headline ov-fig" }, String(m.filter(v => v[3]).length), h("small", null, ` / ${m.length} 판정`)),
        h("ul", { class: "ov-qs" }, m.map(([q, s, word]) => h("li", { title: QDEF[q] ? QDEF[q][1] : null }, h("b", null, q), h("span", { class: "name" }, QDEF[q] ? QDEF[q][0] : ""),
          verdictMark(s, word))))]
        : emptySmall("아직 판정이 없습니다.")];
  });
}
