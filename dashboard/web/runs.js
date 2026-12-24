// trabec research dashboard: 최근 실행: the run list and the words for a run's status.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- 최근 실행 ----------------------------------------------------------------------------------
const STOP = { objective: "수렴: 목적함수", change: "수렴: 변화량", max_iter: "반복 상한", max_seconds: "시간 상한", time: "시간 상한", rule: "규칙으로 멈춤" };
function runTitle(r) {
  if (r.example) return `${r.example}${r.h_mm != null ? ` · h ${r.h_mm} mm` : ""}`;
  if (r.kind === "tests") return "테스트 " + (r.args || []).filter(a => a !== "-m").slice(0, 3).join(" ");
  const args = (r.args || []).map(String), m = args.indexOf("-m");
  const job = args.map(x => /(?:^|\/)editor\/jobs\/(\d+)\//.exec(x)).find(Boolean);  // a problem-editor job's frozen scene
  if (job) return `편집기 작업 #${Number(job[1])}`;
  const a = m >= 0 && args[m + 1] ? args[m + 1] : args.find(x => !x.startsWith("-"));  // "-m trabec.cli" -> trabec.cli
  return a ? a.split("/").pop() : (r.kind || "실행");
}
function device(r) {
  if (r.gpu && r.gpu !== "none") return r.gpu;
  return "CPU" + (r.threads ? " " + r.threads + "스레드" : "");
}
function spark(curve) {
  const pts = (curve || []).filter(p => p && isNum(p.j_ratio));
  if (pts.length < 2) return h("span", { class: "muted" }, "—");
  const W = 96, H = 26, ys = pts.map(p => p.j_ratio), lo = Math.min(...ys), hi = Math.max(...ys);
  const x = i => i / (pts.length - 1) * W, y = v => hi === lo ? H / 2 : (hi - v) / (hi - lo) * H;
  const d = pts.map((p, i) => (i ? "L" : "M") + x(i).toFixed(1) + " " + y(p.j_ratio).toFixed(1)).join("");
  const last = pts[pts.length - 1];
  const s = svg("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `J/J0 ${last.j_ratio.toFixed(3)}`, class: "curve" });
  s.append(svg("path", { d, fill: "none", stroke: "var(--accent)", "stroke-width": 1.5, "stroke-linejoin": "round" }),
    svg("circle", { cx: x(pts.length - 1), cy: y(last.j_ratio), r: 2.5, fill: "var(--accent)" }),
    svg("rect", { width: W, height: H, fill: "transparent" }));
  s._curve = pts.map(p => [p.iteration, p.j_ratio]);
  return [s, h("span", { class: "v num" }, last.j_ratio.toFixed(3))];
}
// "ok" | "failed" | "unknown" from the API; an older body without `status` falls back to the
// exit code, and a local run (no exit code by nature) is never called failed.
function runStatus(r) {
  if (r.status === "ok" || r.status === "failed" || r.status === "unknown") return r.status;
  if (r.returncode === 0) return "ok";
  return r.source === "local" ? "unknown" : "failed";
}
const failed = r => runStatus(r) === "failed";
// A run that stopped on its step or time limit without converging is no result, whatever its
// exit code (the gallery's "미수렴 — 결과 아님", media.py's rule).
const LIMIT_STOPS = new Set(["max_iter", "max_seconds"]);
const unconverged = r => r.converged === false || (r.converged !== true && LIMIT_STOPS.has(r.stopped_by));
// A record that says the design is no result of its own: each has its badge (flagBadges).
const NOT_RESULT_FLAGS = ["synthetic", "unverified", "supplementary", "linked"];
const flagged = r => NOT_RESULT_FLAGS.some(k => r[k] === true);
// The row's status: failed, refused (an output check refused it), unconverged, result (green:
// its own folder's records are FEM evidence, `verification` "fem" from runs.py, the gallery's
// rule; and no flag), ended (the process ended; no claim about the design) or unknown (a local
// run without an exit record).
function runVerdict(r) {
  const rs = runStatus(r);
  if (rs === "failed") return "failed";
  if (r.refused) return "refused";
  if (unconverged(r) || r.verification === "unconverged") return "unconverged";
  if (rs !== "ok") return rs;
  return !flagged(r) && r.verification === "fem" ? "result" : "ended";
}
const RUN_ST = {  // [ink, icon class, icon, word]
  failed: ["bad-ink", "bad", "✕", "실패"], refused: ["warn-ink", "warn", "!", "주의"],
  unconverged: ["warn-ink", "warn", "!", "미수렴"], result: ["good-ink", "ok", "✓", "완료"],
  ended: [null, "unk", "✓", "실행 끝"], unknown: [null, "unk", "?", "기록만"],
};
// The folder's own label as a chip state when it says more than 미상 and is no "fem".
const ownLabel = r => typeof r.verification === "string" && r.verification !== "fem" ? r.verification : "unknown";
// The gallery's chip beside a row's title, or null: 미수렴, or the folder's own label (미상
// without one) for a design without FEM evidence (a flagged run carries its own badge; failed and
// refused rows say so already).
function runChip(r) {
  const v = runVerdict(r);
  if (v === "unconverged") return "unconverged";
  return v === "ended" && r.design && !flagged(r) ? ownLabel(r) : null;
}
// The gallery's chip in the 3D view (which always shows a design), or null for a result or a
// flagged run (its badge says it).
function notResult(r) {
  const v = runVerdict(r);
  if (v === "result" || flagged(r)) return null;
  if (v === "failed" || v === "refused") return "not_a_result";
  return v === "unconverged" ? "unconverged" : ownLabel(r);
}
// The badges of a run's own records, in the run list and the 3D view alike.
function flagBadges(r) {
  return [r.unverified ? h("span", { class: "vbadge unv", title: "대리모델만 거친 설계입니다. FEM 으로 확인하지 않았습니다." }, "UNVERIFIED") : null,
    r.synthetic ? h("span", { class: "vbadge syn", title: "합성 데이터로 만든 설계입니다." }, "SYNTHETIC") : null,
    r.supplementary ? h("span", { class: "vbadge sup", title: SUP_TITLE }, "보조 결과(연결 보정)") : null,
    r.linked ? h("span", { class: "vbadge unv", title: "design.stl 이 링크로 다른 곳의 파일을 가리킵니다. 이 폴더의 기록이 확인한 형상인지 알 수 없습니다." }, "링크된 형상") : null].filter(Boolean);
}
// The gallery's chip (media.js) for a state; its words live there only.
const verChip = (k, small) => window.trabecVer ? window.trabecVer.chip(k, small) : h("span", { class: "ver " + k }, k);
const verTip = k => window.trabecVer ? window.trabecVer.tip(k) : null;
// runs.py keeps one row per Modal batch case; the ids of its worktree copies stay its ids too.
const runIds = r => [r.id, ...(r.copies || [])];
const SUP_TITLE = "0/1 설계를 connect_cut 으로 연결 보정했습니다. 최적화기의 결과가 아닌 보조 결과입니다.";
const EDITOR_TITLE = "문제 편집기에서 돌린 실행입니다. 연구 판정의 근거가 아닙니다.";
function runRow(r) {
  const v = runVerdict(r), [ink, ico, icon, word] = RUN_ST[v], chip = runChip(r);
  const st = h("span", { class: "st" + (ink ? "" : " muted"), style: ink ? `color:var(--${ink})` : null,
    title: v === "unknown" ? "종료 기록이 없는 로컬 실행" : v === "ended" ? "실행이 끝났습니다. 설계가 결과인지는 이 기록만으로 알 수 없습니다."
      : v === "result" ? verTip("fem") : v === "unconverged" ? verTip("unconverged") : null },
    h("span", { class: "ico sm " + ico }, icon), word);
  const meta = [device(r), r.iterations != null ? r.iterations + "회 반복" : null,
    r.converged_by ? STOP[r.converged_by] || r.converged_by : r.stopped_by ? STOP[r.stopped_by] || r.stopped_by : null,
    r.source === "local" ? "로컬" : r.returncode == null ? "종료 코드 없음" : r.returncode !== 0 ? "종료 코드 " + r.returncode : null,
    r.batch_cases > 1 ? `묶음 ${r.batch_cases}건` : null].filter(Boolean).join(" · ");
  const hasCurve = (r.curve || []).length > 1;
  const d3 = r.design && mediaUrl(r.design.url)
    ? r.design.too_large
      ? h("span", { class: "v3d-btn off", title: "STL 파일이 상한 50 MB 를 넘습니다." }, "3D · 50 MB 초과")
      : h("button", { type: "button", class: "v3d-btn", onclick: () => open3d(r), title: r.scene ? "설계 형상과 하중·지지 조건" : "설계 형상 (조건 기록 없음)" }, "3D 보기")
    : null;
  return h("div", { class: "run" },
    h("div", null, st),
    h("div", { style: "min-width:0" }, h("div", { class: "ttl" }, runTitle(r),
      r.editor ? [" ", h("span", { class: "vbadge ed", title: EDITOR_TITLE }, "편집기")] : null,
      flagBadges(r).map(b => [" ", b]), chip ? [" ", verChip(chip, true)] : null, d3 ? [" ", d3] : null),
      h("div", { class: "meta" }, meta, " · ", h("span", { title: r.copies && r.copies.length ? "같은 실행의 다른 사본 포함:\n" + runIds(r).join("\n") : r.id }, when(r.started_at)))),
    h("div", { class: "spark" + (hasCurve ? "" : " empty") }, spark(r.curve)),
    h("div", { class: "r num secs" }, isNum(r.seconds) ? Math.round(r.seconds) + " s" : "—"),
    h("div", { class: "r num cost" }, isNum(r.batch_usd) ? fmtUsd(r.batch_usd, 4) + " USD" : "—",
      r.batch_usd_estimate && isNum(r.batch_usd) ? [h("br"), h("span", { class: "est" }, "추정")] : null,
      r.batch_cases > 1 ? [h("br"), h("span", { class: "muted", style: "font-size:11px" }, "묶음 전체")] : null),
    r.refused ? h("div", { class: "warnline" }, h("span", { class: "ico sm warn" }, "!"), r.refused) : null);
}
// Problem-editor runs (`editor: true`: a path segment starts `editor-`) are kept apart from the
// research runs: their own group in the run list, and never in the research counts or 이상 여부.
const isEditorRun = r => r.editor === true;
function runGroups(rs) {
  return { research: rs.filter(r => !isEditorRun(r)), editor: rs.filter(isEditorRun) };
}
const lastDay = rs => rs.filter(r => r.started_at && Date.now() - Date.parse(r.started_at) < DAY);
const dayCounts = rs => { const d = lastDay(rs); return ` 24시간 ${d.length}건 · 실패 ${d.filter(failed).length}`; };
function runsHead() {
  return h("div", { class: "runs-h" }, h("span", null, "상태"), h("span", null, "실행"), h("span", null, "J/J0 수렴"),
    h("span", { class: "r" }, "시간"), h("span", { class: "r" }, "비용"));
}
function renderRuns() {
  if (!D.runs || !Array.isArray(D.runs.runs)) { section("runs", "최근 실행", null, quiet("runs") || h("p", { class: "quiet" }, "실행 기록 형식이 맞지 않습니다.")); return; }
  const { research: rs, editor } = runGroups(D.runs.runs);
  section("runs", "최근 실행", dayCounts(rs), [
    quiet("runs"),
    rs.length ? [runsHead(), more("runs", rs, runRow, "건 더 보기")]
      : h("p", { class: "muted" }, "실행 기록 없음"),
    editor.length ? h("div", { class: "run-group", "data-group": "editor" },
      h("h3", null, "편집기", h("span", { class: "muted num" }, dayCounts(editor))),
      runsHead(), more("runs-editor", editor, runRow, "건 더 보기"),
      h("p", { class: "foot" }, "편집기 실행은 연구 판정의 근거가 아닙니다. 위의 집계와 이상 여부에 넣지 않습니다.")) : null]);
}

// sparkline hover: iteration and J/J0 under the pointer
document.addEventListener("pointermove", e => {
  const tip = $("tip"), s = e.target.closest && e.target.closest("svg.curve");
  if (!s || !s._curve) { tip.style.display = "none"; return; }
  const pts = s._curve, b = s.getBoundingClientRect();
  const i = Math.max(0, Math.min(pts.length - 1, Math.round((e.clientX - b.left) / b.width * (pts.length - 1))));
  tip.textContent = `${pts[i][0] ?? "—"}회 · J/J0 ${pts[i][1].toFixed(3)}`;
  tip.style.left = e.clientX + "px"; tip.style.top = b.top + "px"; tip.style.display = "block";
});
