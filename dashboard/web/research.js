// trabec research dashboard: 연구: the lanes of work and the verdicts Q1-Q4.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- 작업 갈래 ----------------------------------------------------------------------------------
const LANE = {
  fixing: ["수정", "--s-fixing", 0], blocked: ["막힘", "--s-blocked", 0], review: ["검토", "--s-review", 1],
  waiting_merge: ["머지 대기", "--s-merge", 2], in_progress: ["진행", "--s-progress", 3], queued: ["대기", "--s-queued", 4],
  done: ["완료", "--s-done", 5],
};
const PR_STATE = { open: "열림", draft: "초안", merged: "머지됨", closed: "닫힘" };
function renderLanes() {
  if (!D.state || !D.state.data) {
    section("lanes", "작업 갈래", null, quiet("state") || h("p", { class: "quiet" }, "state.json 을 읽지 못했습니다."));
    return;
  }
  const prList = (D.prs && D.prs.prs) || [];
  const byNum = new Map(prList.map(p => [p.number, p])), byHead = new Map(prList.map(p => [p.head, p]));
  const rank = l => (LANE[l.status] || [, , 9])[2];
  const lanes = (D.state.data.lanes || []).slice().sort((a, b) =>
    rank(a) - rank(b) || (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0));
  const row = l => {
    const s = LANE[l.status] || [l.status, "--s-done"];
    const pr = (l.pr != null && byNum.get(l.pr)) || (l.branch && byHead.get(l.branch)) || null;
    const chip = h("span", { class: "chip" }, s[0]);
    chip.style.setProperty("--c", `var(${s[1]})`);
    let prTag = null;
    if (pr) {
      const label = `PR #${pr.number} ${PR_STATE[pr.state] || pr.state}`;
      const href = safeHref(pr.url);
      prTag = href ? h("a", { class: "pr", href, target: "_blank", rel: "noopener noreferrer" }, label) : h("span", { class: "pr" }, label);
    } else if (l.pr != null) prTag = h("span", { class: "pr" }, `PR #${l.pr}`);
    return h("div", { class: "lane" },
      h("span", null, chip),
      h("div", { style: "min-width:0" },
        h("div", { class: "nm" }, `${l.id} · ${l.name}`, l.phase ? h("span", { class: "tag" }, l.phase) : null, prTag),
        h("div", { class: "sm", title: l.summary }, l.summary)),
      h("div", { class: "next" }, l.next || "—"),
      h("div", { class: "when" }, when(l.updated_at)));
  };
  const active = lanes.filter(l => l.status !== "done" && l.status !== "queued").length;
  const counts = Object.entries(LANE).map(([k, v]) => [v[0], lanes.filter(l => l.status === k).length]).filter(c => c[1]);
  section("lanes", "작업 갈래", ` ${active}개 진행 중` + counts.map(c => ` · ${c[0]} ${c[1]}`).join(""), [
    quiet("state"),
    FAILED.prs ? h("p", { class: "quiet" }, "PR 정보를 불러오지 못해 PR 표시는 비어 있을 수 있습니다.") : null,
    lanes.length ? h("div", { class: "lanes" }, more("lanes", lanes, row, "개 더 보기")) : h("p", { class: "muted" }, "갈래 없음")]);
}

// ---- 판정 Q1–Q4 ---------------------------------------------------------------------------------
const QDEF = {  // fixed in the spec (2026-12-20 trabec design); not data
  Q1: ["더 빠른가", "확인 시간 중앙값이 가장 강한 FEM 기준선보다 2배 이상 빠름"],
  Q2: ["품질 손실", "평가 변형 80 % 이상에서 컴플라이언스 차이 2 % 이하"],
  Q3: ["불확실성 신호", "순위 상관 0.5 이상, 나쁜 단계 80 % 이상 포착, 고정 주기보다 나음"],
  Q4: ["하중 불확실성", "겹침 0.9 미만, 안 쓴 하중 표본에서 평균+kσ 가 흩어짐보다 낮음"],
};
const VLAB = { pass: "통과", fail: "실패", none: "아직 없음", incomplete: "진행 중", unknown: "판독 불가" };
const VCLS = new Set(Object.keys(VLAB));
// A supplementary result is never a verdict: how it compares with the criterion, as a reference.
const SUP_VLAB = { pass: "기준 충족(참고)", fail: "기준 미달(참고)" };
function supLine(x) {
  return [x.example && `${x.example}${x.h_mm != null ? " h " + x.h_mm + " mm" : ""}`,
    SUP_VLAB[x.status] || VLAB[x.status] || x.status, "판정에 쓰지 않음"].filter(Boolean).join(" · ");
}
// The evidence numbers of a q4-style result, one entry per sigma: "σ 30° IoU 0.62 · 이득 0.18 ·
// 산포 0.031", or "σ 45° 무효" when its designs were refused. Missing numbers show as "—".
function sigmaEvidence(sigmas) {
  if (!sigmas || typeof sigmas !== "object") return [];
  const f = (v, d) => isNum(v) ? v.toFixed(d) : "—";
  return Object.entries(sigmas).map(([s, v]) => v && v.invalid ? `σ ${s}° 무효`
    : `σ ${s}° IoU ${f(v && v.iou, 2)} · 이득 ${f(v && v.gain, 3)} · 산포 ${f(v && v.scatter, 3)}`);
}

function renderVerdicts() {
  if (!D.verdicts || !Array.isArray(D.verdicts.verdicts)) { section("verdicts", "판정 Q1–Q4", null, quiet("verdicts") || h("p", { class: "quiet" }, "판정 형식이 맞지 않습니다.")); return; }
  const vs = D.verdicts.verdicts, n = s => vs.filter(v => v.status === s).length;
  section("verdicts", "판정 Q1–Q4", ` 통과 ${n("pass")} · 실패 ${n("fail")} · 없음 ${n("none")}`, [
    quiet("verdicts"),
    h("div", { class: "qgrid" }, vs.map(v => {
      // the headline is never a supplementary result (a repaired 0/1 cut): those get a badge line
      const rs = v.results || [], r = rs.find(x => !x.supplementary), q = QDEF[v.question];
      const sup = rs.filter(x => x.supplementary);
      const ev = r ? [r.example && `${r.example}${r.h_mm != null ? " h " + r.h_mm + " mm" : ""}`,
        r.passed_sigmas && r.passed_sigmas.length ? "통과 σ " + r.passed_sigmas.join(", ") + "°" : null,
        ...sigmaEvidence(r.sigmas), r.error].filter(Boolean).join(" · ") : "";
      return h("div", { class: "q" },
        h("div", { class: "top" }, h("span", { class: "id" }, v.question),
          h("span", { class: "vchip " + (VCLS.has(v.status) ? v.status : "unknown") }, VLAB[v.status] || v.status)),
        h("div", { style: "font-weight:600;font-size:13px" }, q ? q[0] : ""),
        h("div", { class: "crit" }, q ? q[1] : ""),
        r ? h("div", { class: "ev", title: r.root && r.path ? r.root + "/" + r.path : null }, ev || "—", " ", h("span", { class: "muted" }, "· ", when(r.file_mtime))) : null,
        sup.map(x => h("div", { class: "ev sup", title: [x.label, x.root && x.path ? x.root + "/" + x.path : null].filter(Boolean).join("\n") || null },
          h("span", { class: "vbadge sup" }, x.badge || "보조 결과(연결 보정)"), " ", supLine(x),
          " ", h("span", { class: "muted" }, "· ", when(x.file_mtime)))));
    })),
    h("p", { class: "foot" }, "판정 파일(q1.json–q4.json)이 있을 때만 표시합니다. 기준은 설계서에 고정입니다. 연결 보정한 0/1 설계의 결과는 보조 결과로만 표시하고 판정에 쓰지 않습니다.")]);
}
