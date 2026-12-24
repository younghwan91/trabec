// trabec research dashboard: 개요: what is wrong and what needs a look.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- 진행: the whole and its phases ------------------------------------------------------------------
function renderProgress() {
  const el = $("progress"), st = D.state && D.state.data;
  if (!st) {
    el.replaceChildren(h("span", { class: "quiet" }, FAILED.state ? "진행률을 불러오지 못했습니다." : "진행률 없음 (state.json)"));
    return;
  }
  const o = st.overall || {};
  el.replaceChildren(
    h("div", { class: "big num", title: o.note || null }, fmtPct(o.percent), h("small", null, " %"), est(o.estimate && isNum(o.percent))),
    h("div", { role: "img", "aria-label": `전체 ${fmtPct(o.percent)} %` }, bar(o.percent)),
    h("div", { class: "phases", style: "grid-column:1/-1" }, (st.phases || []).map(p =>
      h("div", { class: "phase", title: p.name + (p.note ? " — " + p.note : "") },
        h("div", { class: "lab" },
          h("span", null, h("b", null, p.id), " ", h("span", { class: "name" }, p.name)),
          h("span", { class: "num", style: "white-space:nowrap" }, fmtPct(p.percent), " %", est(p.estimate && isNum(p.percent)))),
        bar(p.percent, null, true)))));
}

// ---- 이상 여부: 고장 (bad) and 주의 (warn), judged on the page ----------------------------------
function problems() {
  const out = [];  // {level, title, sub, at}
  for (const k of ENDPOINTS) if (FAILED[k]) out.push({ level: k === "prs" ? "warn" : "bad", title: `/api/${k} 응답 없음`, sub: FAILED[k] });
  if (D.state && D.state.ok === false) out.push({ level: "bad", title: "state.json 오류", sub: (D.state.errors || []).join("; ") });
  for (const w of (D.state && D.state.warnings) || []) out.push({ level: "warn", title: "state.json 항목을 뺐습니다", sub: w });
  for (const w of (D.runs && D.runs.warnings) || []) out.push({ level: "warn", title: "실행 기록 경로 건너뜀", sub: w });
  if (D.state && D.state.data) {
    const sd = D.state.data, ahead = [sd.updated_at, ...(sd.lanes || []).map(l => l.updated_at)].filter(t => t && isFuture(t));
    if (ahead.length) out.push({ level: "warn", title: "state.json 시각이 미래입니다", sub: `${ahead.length}곳 · 시간대를 확인하세요 (KST 를 UTC 로 적었을 수 있음)` });
    if (isStale(sd.updated_at)) out.push({ level: "warn", title: `state.json 이 ${STALE_H}시간 넘게 갱신되지 않았습니다`, sub: "진행 기록이 멈췄을 수 있습니다", at: sd.updated_at });
  }
  for (const k of ["runs", "spend", "verdicts"]) for (const e of (D[k] && D[k].errors) || []) out.push({ level: "bad", title: `${k} 읽기 오류`, sub: e });
  if (D.spend && D.spend.ledger && D.spend.ledger.error) out.push({ level: "warn", title: "원장 머리말 못 읽음", sub: D.spend.ledger.error });
  if (D.prs && D.prs.error) out.push({ level: "warn", title: "PR 목록 못 가져옴", sub: D.prs.error });
  if (D.spend && D.spend.total) {
    const t = spendTotal();
    if (isNum(t.used) && isNum(t.cap) && t.used > t.cap) out.push({ level: "bad", title: "총예산 초과", sub: `${fmtUsd(t.used)} / ${fmtUsd(t.cap)} USD` });
    for (const p of phaseRows()) {
      const r = ratio(p.used, p.cap);
      if (r != null && r >= 80) out.push({ level: r > 100 ? "bad" : "warn", title: `${p.phase} 상한 ${Math.round(r)} %`, sub: `${fmtUsd(p.used)} / ${fmtUsd(p.cap)} USD` });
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
    if (failed(r)) out.push({ level: "warn", title: `실행 실패 · ${r.returncode == null ? "종료 코드 없음" : "종료 코드 " + r.returncode}`, sub: runTitle(r) + " · " + r.out_dir, at: r.started_at });
    else if (r.refused) out.push({ level: "warn", title: "출력 검사 거절", sub: runTitle(r) + " · " + r.refused, at: r.started_at });
  }
  return out;
}
// The headline: red with any 고장, amber while 주의 lines are listed, green only with neither.
function healthHead(bad, warn) {
  if (bad) return ["bad", "✕", `고장 ${bad}건`];
  if (warn) return ["warn", "!", `고장 없음 · 주의 ${warn}건`];
  return ["ok", "✓", "고장 없음"];
}
function renderHealth() {
  const ps = problems(), bad = ps.filter(p => p.level === "bad"), warn = ps.filter(p => p.level === "warn");
  const [hc, hi, ht] = healthHead(bad.length, warn.length);
  const head = [h("span", { class: "ico " + hc }, hi), ht];
  const row = p => h("li", null,
    h("span", { class: "ico sm " + p.level }, p.level === "bad" ? "✕" : "!"),
    h("div", null, h("div", null, p.title), h("div", { class: "sub" }, p.sub || "")),
    h("span", { class: "muted", style: "font-size:12px" }, p.at ? when(p.at) : ""));
  const sorted = bad.concat(warn);
  section("health", "이상 여부", ` 고장 ${bad.length} · 주의 ${warn.length}`, [
    h("div", { class: "hbig" }, head),
    sorted.length ? h("ul", { class: "plist" }, more("health", sorted, row, "건 더"))
      : h("p", { class: "muted", style: "margin:0" }, "주의할 것도 없습니다."),
    h("p", { class: "foot" }, "고장: API 응답 없음, 읽기 오류, 총예산 초과. 주의: 지난 24시간의 실패·거절 실행, 상한 80 % 이상, 원장·PR 못 읽음.")]);
}

// ---- 한눈에: each view's one line, and the way to it ------------------------------------------------
function renderHome() {
  const runs = D.runs && Array.isArray(D.runs.runs) ? runGroups(D.runs.runs).research : null;
  const t = D.spend && D.spend.total ? spendTotal() : null, vs = (D.verdicts && D.verdicts.verdicts) || [];
  const waits = ((D.state && D.state.data && D.state.data.decisions_pending) || []).length + pendingScenes().length;
  const item = (view, text) => h("li", null, h("button", { type: "button", class: "btn quiet-btn", onclick: () => goTo(view) },
    glyph(view), h("b", null, VIEWS[view]), h("span", { class: "muted num" }, text)));
  fill($("home"), h("h2", null, "한눈에"), h("ul", { class: "home-list" },
    item("inbox", waits ? `${waits}건이 기다립니다` : "정할 것이 없습니다"),
    item("runs", runs ? `기록 ${runs.length}건 ·${dayCounts(runs)}` : "실행 기록 없음"),
    item("spend", t ? `${fmtUsd(t.used)} / ${fmtUsd(t.cap, 0)} USD` : "지출 기록 없음"),
    item("research", vs.length ? `판정 통과 ${vs.filter(v => v.status === "pass").length} / ${vs.length}` : "판정 없음")));
}
