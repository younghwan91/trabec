// trabec research dashboard: 최근 실행: the run list and the words for a run's status.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- 최근 실행 ----------------------------------------------------------------------------------
const STOP = { objective: "목적함수 수렴", change: "변화량 수렴", max_iter: "반복 상한", max_seconds: "시간 상한", time: "시간 상한", rule: "규칙으로 멈춤" };
function runTitle(r) {  // a line may break before the dot, never inside "h 2 mm" (no-break spaces)
  const h_mm = r.h_mm != null ? ` ·\u00a0h\u00a0${r.h_mm}\u00a0mm` : "";
  if (r.example) return r.example + h_mm + (r.task === "measurement" ? " ·\u00a0측정" : "");
  if (r.kind === "tests") return "테스트 " + (r.args || []).filter(a => a !== "-m").slice(0, 3).join(" ");
  if (r.job != null) return "편집기 실행" + h_mm;  // its problem is not on record
  const args = (r.args || []).map(String), m = args.indexOf("-m");
  const a = m >= 0 && args[m + 1] ? args[m + 1] : args.find(x => !x.startsWith("-"));  // "-m trabec.cli" -> trabec.cli
  return (r.task === "measurement" ? "측정 " : "") + (a ? a.split("/").pop() : r.kind && r.kind !== "unknown" ? r.kind : "실행");
}
// The share of the design space a run was allowed to fill, "8.7%", or null when no record says so. J0 and J/J0 go
// with it: where runs of one problem and h differ in it, it stands with their name (runVolumeTold).
const runVolume = r => isNum(r.volume_fraction) ? fmtPercent(r.volume_fraction * 100, { digits: 1 }) : null;
// VOLUMES.mixed: the titles with several volumes, of the last answer of /api/runs.
const VOLUMES = { of: null, mixed: new Set() };
function runVolumeTold(r) {
  const runs = (D.runs && D.runs.runs) || null;
  if (VOLUMES.of !== runs) {
    const seen = new Map();
    for (const q of runs || []) if (runVolume(q)) seen.set(runTitle(q), (seen.get(runTitle(q)) || new Set()).add(runVolume(q)));
    Object.assign(VOLUMES, { of: runs, mixed: new Set([...seen].filter(([, v]) => v.size > 1).map(([t]) => t)) });
  }
  return runVolume(r) && VOLUMES.mixed.has(runTitle(r)) ? "부피\u00a0" + runVolume(r) : null;
}
// The device its record names ("cuda (Tesla T4)", "cpu"), else the one that was asked for.
function device(r) {
  const on = String(r.device || ""), asked = r.gpu && r.gpu !== "none" ? r.gpu : null;
  if (/^cpu/i.test(on) || (!on && r.gpu === "none")) return "CPU" + (r.threads ? " " + r.threads + "스레드" : "");
  const card = (/\((.+)\)/.exec(on) || [])[1] || (/^cuda/i.test(on) ? asked || "GPU" : on);
  return card.replace(/^(?:NVIDIA |Tesla )+/, "") || asked || "장치 기록 없음";
}
// The height (0..1) of a J/J0 on the small curves' one scale: log, from CURVE_FLOOR at the lower edge to
// 1 at the top. No line marks that edge, which would read as zero: the lines are the decades 0.1 and 0.01. Linear would press every converged tail flat against the floor.
const CURVE_FLOOR = 0.005;
const curveHeight = v => Math.max(0, Math.min(1, 1 - Math.log(Math.max(v, CURVE_FLOOR)) / Math.log(CURVE_FLOOR)));
const CURVE_DECADES = [0.1, 0.01];
// The decades' lines across a w wide small chart; y: a J/J0 to its place.
const curveDecades = (w, y) => svg("path", { d: CURVE_DECADES.map(v => `M0 ${y(v).toFixed(1)}H${w}`).join(""), class: "decades" });
// Reading a chart with a pointer: at(clientX) while it reads, end() once it does not. A mouse reads where it
// hovers. A finger on a chart mostly wants to scroll the page: it reads when it moves sideways or rests, and
// the reading ends with it, lifted or taken over by the scroll (pointercancel).
const READ_REST_MS = 250, READ_SLOP = 6;
function readCurve(el, at, end) {
  let from = null, rest = 0, on = false, read = false;  // read: this press was a reading (a finger's, or a mouse that dragged), so its click opens nothing
  const start = (x, reads = true) => { clearTimeout(rest); on = true; read = reads; at(x); };
  const stop = () => { clearTimeout(rest); from = null; if (on) { on = false; end(); } };
  el.addEventListener("pointerdown", e => {
    if (e.pointerType === "mouse") { start(e.clientX, false); from = { x: e.clientX }; return; }
    stop();
    read = false;
    if (e.isPrimary === false) return;
    from = { x: e.clientX, y: e.clientY };
    rest = setTimeout(() => start(from.x), READ_REST_MS);
  });
  el.addEventListener("pointermove", e => {
    if (e.pointerType === "mouse") { start(e.clientX, !!e.buttons && (read || (!!from && Math.abs(e.clientX - from.x) > READ_SLOP))); return; }
    if (on) { start(e.clientX); return; }
    if (!from) return;
    const dx = Math.abs(e.clientX - from.x), dy = Math.abs(e.clientY - from.y);
    if (dx > READ_SLOP && dx > dy) start(e.clientX); else if (dy > READ_SLOP) stop();
  });
  for (const t of ["pointerup", "pointercancel", "pointerleave"]) el.addEventListener(t, e => { if (e.pointerType !== "mouse" || t === "pointerleave") stop(); });
  el.addEventListener("click", e => { if (read) e.stopPropagation(); });
}
// A run's curve, small: every row on the same scale, so two rows compare by eye. A run that is no result is grey with an open end mark. A pointer or the
// arrow keys read it (runsRead).
function spark(curve, { result = true, of = "", f = null, w: W = 112 } = {}) {  // of: whose it is, in words; f: its data-f; w: its width
  const pts = (curve || []).filter(p => p && isNum(p.j_ratio));
  if (pts.length < 2) return h("span", { class: "muted" }, "—");
  const H = 28;
  const x = i => i / (pts.length - 1) * W, y = v => H - 1 - curveHeight(v) * (H - 3);
  const d = pts.map((p, i) => (i ? "L" : "M") + x(i).toFixed(1) + " " + y(p.j_ratio).toFixed(1)).join("");
  const last = pts[pts.length - 1];
  const s = svg("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "runs-curve" + (result ? "" : " no"), tabindex: -1, role: "slider",
    "aria-label": of ? `${of}, 수렴 곡선` : "수렴 곡선", "aria-valuemin": 0, "aria-valuemax": pts.length - 1 });
  if (f) s.dataset.f = f;
  s.append(curveDecades(W, y), svg("path", { d, class: "line" }),
    svg("path", { d: "", class: "at" }),
    svg("rect", { x: W - 2.5, y: y(last.j_ratio) - 2.5, width: 5, height: 5, class: "end" }),
    svg("rect", { width: W, height: H, fill: "transparent" }));
  s._curve = pts;
  curveSay(s, pts.length - 1);
  s.addEventListener("mousedown", e => e.preventDefault());  // a click opens the run; the focus is the keyboard's
  readCurve(s, px => { const b = s.getBoundingClientRect(); runsRead(s, Math.round((px - b.left) / b.width * (pts.length - 1))); }, runsReadEnd);
  return s;
}
// A run's own J/J0: the FEM value of its 0/1 design when it has one (`j_ratio_of` "design"), else J of
// its last step, a grey density. The two never rank against each other, and a step's value always says
// what it is. The curve's points are steps, so its end is not the design's value.
const runJ = r => isNum(r.j_ratio) ? r.j_ratio : null;
const ofDesign = r => r.j_ratio_of === "design";
// What the number is measured against (trabec/topopt/optimize.py, J0): neither the first design nor a reference.
const J0_BLOCK = "허용 부피를 고르게 채운 블록의 J";
const J0_TITLE = `J0는 ${J0_BLOCK}입니다.`;
const STEP_TITLE = "0/1 설계의 값이 없어 마지막 반복의 값을 보여 줍니다. 설계의 값이 아닙니다.";
// What the figure is, as far as the records bear it out: a FEM value only where the check's record was read.
const jWhat = r => !ofDesign(r) ? "마지막 반복(설계 값 아님)" : { missing: "0/1 설계의 값(FEM 확인 기록 없음)", unreadable: "0/1 설계의 값(FEM 확인 기록을 읽지 못함)" }[r.fem_record] || "0/1 설계의 FEM 값";
const jWords = r => runJ(r) == null ? null : r.j_ratio.toFixed(3) + (ofDesign(r) ? "" : " (마지막 반복, 설계 값 아님)");
// The curve with its points counted like the record's own number of iterations: the runner numbers its
// steps from 0, so 534 iterations end at step 533.
function runCurve(r) {
  const pts = r.curve || [], last = pts.length ? pts[pts.length - 1].iteration : null;
  return isNum(last) && r.iterations === last + 1 ? pts.map(p => isNum(p.iteration) ? { ...p, iteration: p.iteration + 1 } : p) : pts;
}
const curveWords = p => `${p.iteration ?? "—"}회 · J/J0 ${p.j_ratio.toFixed(3)}`;
// What the curve answers when it is asked: the point that is read, or where it ends.
function curveSay(s, k) {
  s.setAttribute("aria-valuenow", k);
  s.setAttribute("aria-valuetext", (k === s._curve.length - 1 ? "끝 " : "") + curveWords(s._curve[k]));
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
// Every state of a run that holds, the one that marks it first: running or aborted (its records say it has not
// ended; then only what the optimiser itself said, unconverged), else its problems: refused (the FEM check refused its 0/1 design), failed (the
// process broke), unconverged; without any, result (green: its own folder's records are FEM evidence,
// `verification` "fem" from runs.py, the gallery's rule; and no flag), ended (the process ended; no claim about
// the design) or unknown (a local run without an exit record). A test or a measurement has no design to judge.
const NO_DESIGN = new Set(["tests", "measurement"]);
function runStates(r) {
  const rs = runStatus(r), own = NO_DESIGN.has(r.task) ? null : r.verification;
  if (rs !== "failed" && (own === "running" || own === "aborted")) return unconverged(r) ? [own, "unconverged"] : [own];
  const design = !NO_DESIGN.has(r.task), out = [design && (r.refused || own === "refused") ? "refused" : null, rs === "failed" ? "failed" : null,
    design && (unconverged(r) || own === "unconverged") ? "unconverged" : null].filter(Boolean);
  if (out.length) return out;
  return [rs !== "ok" ? rs : !flagged(r) && own === "fem" ? "result" : "ended"];
}
const runVerdict = r => runStates(r)[0];
const RUN_ST = {  // [ink, icon class, icon, word]
  failed: ["bad-ink", "bad", "✕", "실패"], refused: ["warn-ink", "warn", "!", "0/1 거부"],
  unconverged: ["warn-ink", "warn", "!", "미수렴"], result: ["good-ink", "ok", "✓", "FEM 확인"],
  running: ["warn-ink", "warn", "…", "진행 중"], aborted: ["bad-ink", "bad", "✕", "중단됨"],
  ended: [null, "unk", "–", "실행 끝"], unknown: [null, "unk", "?", "기록만"],
};
// The folder's own label as a chip state when it says more than 미상 and is no "fem".
const ownLabel = r => typeof r.verification === "string" && r.verification !== "fem" ? r.verification : "unknown";
// The gallery's chip of a row, or null: a state the gallery has too, or the folder's own label (미상 without
// one) for a design without FEM evidence (a flagged run carries its own badge; a failed row says so already).
const VER_STATES = new Set(["running", "aborted", "refused", "unconverged"]);
function runChip(r) {
  const v = runVerdict(r);
  if (VER_STATES.has(v)) return v;
  return v === "ended" && r.design && !flagged(r) ? ownLabel(r) : null;
}
// The gallery's chip (a key of media.js VER) of a run whose design is shown, in the gallery and in 3D, or null for a
// result or a flagged run (its badge says it).
function notResult(r) {
  const v = runVerdict(r);
  if (v === "result" || flagged(r)) return null;
  if (v === "failed") return r.verification === "aborted" ? "aborted" : "not_a_result";
  return VER_STATES.has(v) ? v : ownLabel(r);
}
// The badges of a run's own records, in the run list and the 3D view alike.
function flagBadges(r) {
  return [r.unverified ? h("span", { class: "vbadge unv", title: "대리모델만 거친 설계입니다. FEM으로 확인하지 않았습니다." }, FLAG_WORD.unverified) : null,
    r.synthetic ? h("span", { class: "vbadge syn", title: "합성 데이터로 만든 설계입니다." }, FLAG_WORD.synthetic) : null,
    r.supplementary ? h("span", { class: "vbadge sup", title: SUP_TITLE }, FLAG_WORD.supplementary) : null,
    r.linked ? h("span", { class: "vbadge unv", title: "design.stl이 링크로 다른 곳의 파일을 가리킵니다. 이 폴더의 기록이 확인한 형상인지 알 수 없습니다." }, FLAG_WORD.linked) : null].filter(Boolean);
}
// A run in the words that are heard: its name and folder, and its state. `always`: a result says so, too (a button that
// opens a run); without it only a run that is no result does (a row's header, a curve, a 3D button).
const FLAG_WORD = { unverified: "UNVERIFIED", synthetic: "SYNTHETIC", supplementary: "보조 결과(연결 보정)", linked: "링크된 형상" };
const runCalled = r => [runTitle(r), runVolumeTold(r), runName(r)].filter(Boolean).join(" ");
function runStateWords(r) {
  const all = runStates(r), v = all[0], none = !r.design && runJ(r) == null && !VER_STATES.has(v);  // it left nothing that could be taken for a result
  return [...all.map(k => RUN_ST[k][3]), ...NOT_RESULT_FLAGS.filter(k => r[k] === true).map(k => FLAG_WORD[k]), v === "result" || none ? null : "결과 아님"].filter(Boolean).join(", ");
}
const runHeard = (r, always = false) => runCalled(r) + (always || runVerdict(r) !== "result" ? ", " + runStateWords(r) : "");
// The gallery's chip (media.js) for a state; its words live there only.
const verChip = (k, small) => window.trabecVer ? window.trabecVer.chip(k, small) : h("span", { class: "ver " + k }, k);
const verTip = k => window.trabecVer ? window.trabecVer.tip(k) : null;
// runs.py keeps one row per Modal batch case; the ids of its worktree copies stay its ids too.
const runIds = r => [r.id, ...(r.copies || [])];
const SUP_TITLE = "0/1 설계를 connect_cut으로 연결 보정했습니다. 최적화가 낸 결과가 아닌 보조 결과입니다.";
const EDITOR_TITLE = "문제 편집기에서 돌린 실행입니다. 연구 판정의 근거가 아닙니다.";
// Where the run's record lives, in the reader's words: the batch without its time stamp, and the
// case when the batch has several. A run of the problem editor is its job, as the editor's own list says.
function runName(r) {
  if (r.job != null) return `작업 #${r.job}`;
  const dir = String(r.out_dir || "").replace(/-\d{8}T\d{6}Z$/, "").split("/").slice(-2).join("/");
  return r.batch_cases > 1 && r.case ? `${dir} ${r.case}` : dir;
}
// "evaluate_binary: ... in 2 different components" in the reader's words; any other text as it is.
function refusedText(text, pieces = null) {
  const m = /not connected.*?(\d+) different components/.exec(text);
  if (m) return `설계가 끊어져 하중과 지지가 ${m[1]}조각에 나뉘어 있음`;
  return /solid cells float/.test(text) ? (pieces > 1 ? `설계가 ${pieces}조각으로 나뉘어, ` : "설계에 ") + "지지에 붙지 않은 조각이 있음" : text;
}
// The seconds a run was allowed when it was stopped for passing them, else null.
function runTimeout(r) {
  const m = /^timed out after ([\d.]+) s$/m.exec(r.error_tail || "");
  return m ? Math.round(Number(m[1])) : null;
}
// The last count of a test run's own output, {failed, error, passed}, or null.
function testCounts(text) {
  const line = [...text.matchAll(/^.*\b\d+ (?:failed|passed|errors?)\b.* in [\d.]+s\b.*$/gm)].pop(), n = { failed: 0, error: 0, passed: 0 };
  if (!line) return null;
  for (const m of line[0].matchAll(/(\d+) (failed|passed|error)/g)) n[m[2]] = Number(m[1]);
  return n;
}
// Why a failed run ended, as far as its record shows it: {short: for a row, text: a sentence, next: what to do or "",
// known: whether a cause is on record}. The list, the drawer, the search and 개요 all ask here.
function runFailure(r) {
  const t = r.error_tail || "", cap = runTimeout(r), n = testCounts(t), tests = isTest(r), said = failureWords(t, r), next = tests ? "" : said.next;
  if (cap != null) return { short: `제한 시간 ${cap}초 초과`, text: `제한 시간 ${cap}초를 넘겨 멈췄습니다.`, next, known: true };
  if (n && (n.failed || n.error)) {
    const passed = n.passed ? `${n.passed}개 통과` : null;
    return { short: "테스트 " + [n.failed ? `${n.failed}개 실패` : null, n.error ? `${n.error}개 오류` : null, passed].filter(Boolean).join(", "), next: "", known: true,
      text: `테스트 ${[n.failed ? `${n.failed}개가 실패` : null, n.error ? `${n.error}개가 오류로 중단` : null].filter(Boolean).join("하고 ")}${n.error ? "되었" : "했"}습니다${passed ? `(${passed})` : ""}.` };
  }
  // without an exit code the last words of the output are not known to be what ended it
  if (r.returncode == null) return { short: "종료 코드 없음", text: "종료 코드 없이 끝났습니다. 제한 시간을 넘겼거나 강제로 종료되었을 수 있습니다.", next: "", known: false };
  if (said.raw != null) return tests ? { short: "테스트가 오류로 멈췄습니다", text: "테스트가 오류로 멈췄습니다.", next, known: true } : { short: said.short, text: said.text, next, known: true };
  return { short: `종료 코드 ${r.returncode}`, text: `오류로 끝났습니다(종료 코드 ${r.returncode}).`, next: "", known: false };
}
// Why the run ended, in a few words, or null when no record says so.
function runWhy(r) {
  const q4 = q4Refused(r);
  if (q4) return `${q4Where(q4)}에서 0/1 거부`;
  if (r.refused) return refusedText(r.refused, r.components) + (failed(r) && r.returncode != null ? `, 종료 코드 ${r.returncode}` : "");
  if (failed(r) && r.source !== "local") return runFailure(r).short;
  const by = r.converged_by || r.stopped_by;
  return by ? STOP[by] || by : null;
}
function fmtSecs(s) {
  if (!isNum(s)) return "—";
  const t = Math.round(s), m = Math.floor(t / 60);
  return t < 60 ? `${t}초` : t < 3600 ? `${m}분${t % 60 ? ` ${t % 60}초` : ""}` : `${Math.floor(m / 60)}시간${m % 60 ? ` ${m % 60}분` : ""}`;
}
// The state's mark, with the longer words as its tooltip.
const RUN_TONE = { ok: "good", warn: "warn", bad: "bad", unk: "" };
function runState(r, small = false, v = runVerdict(r)) {
  const [, ico, , word] = RUN_ST[v];
  return mark(word, RUN_TONE[ico], { small, title: v === "unknown" ? "종료 기록이 없는 실행" : v === "ended" ? "실행이 끝났습니다. 설계가 결과인지는 이 기록만으로 알 수 없습니다."
      : v === "result" ? verTip("fem") : v === "unconverged" ? verTip("unconverged") : null });
}
// The marks of a run in this view, [state, what stands beside the name or null]: a state the gallery has too is its
// chip, which says 결과 아님, so that one fact has one mark; beside it the words of its other problems, or its folder's label.
const runOthers = (r, small = false) => runStates(r).slice(1).map(k => runState(r, small, k));
function runMarkPair(r, small = false) {
  const chip = runChip(r), of = k => VER_STATES.has(k) ? verChip(k, small) : runState(r, small, k), first = runVerdict(r), rest = runOthers(r, small);
  return [of(first), rest.length ? rest : chip && chip !== first ? verChip(chip, small) : null];
}
// The time a run is listed under and what it is: its start, else a local run's end or its last record; null without any.
function runAt(r) {
  const [at, word] = r.started_at ? [r.started_at, "시작"] : r.ended_at ? [r.ended_at, "끝"] : [r.written_at, "마지막 기록"];
  return at ? { at, word } : null;
}
const runWhen = r => { const t = runAt(r); return !t ? "—" : [when(t.at), t.word === "시작" ? null : t.word === "끝" ? " 끝" : h("span", { class: "sub" }, " " + t.word)]; };
const run3dButton = r => way3d(r, { "data-f": r.id + "|3d", title: r.scene ? "설계 형상과 하중·지지 조건" : "설계 형상 (조건 기록 없음)" });
// What a row's time and cost are of, in visible words, where they are not simply the run's: those of a continued run
// are its last part's, while its iterations count from the first part on.
function runSpan(r) {
  const part = r.chain ? "마지막 부분" : null, say = (...words) => words.filter(Boolean).join(", ");
  return { time: isNum(r.seconds) ? say(part, r.seconds_from === "wall" ? "준비 포함" : null) : "",
    cost: isNum(r.batch_usd) ? say(part, r.batch_cases > 1 ? `${r.batch_cases}건 합계` : null, r.batch_usd_estimate ? null : "청구") : "" };
}
// A row's name: problem and h, and what the J/J0 beside it is of where the runs differ in it. Its folder stands below.
const runNamed = r => h("span", { class: "run-id", title: runTitle(r) }, h("b", null, r.example || runTitle(r)), r.example ? runHeight(r) : null, runVolumeTold(r) ? h("span", { class: "vol num" }, runVolumeTold(r)) : null);
// A row's curve takes the width a large window adds, in steps, so that the name beside it stands in no hole.
const sparkWidth = (w = innerWidth) => 112 + 64 * Math.max(0, Math.min(6, Math.floor((w - 1472) / 64)));
addEventListener("resize", () => { if (D.runs && RUNS_UI.spark !== sparkWidth()) { RUNS_UI.drawn = null; renderRuns(); } });
// While a phone's list is choosing (RUNS_UI.choosing), the row is one target that picks: no name, curve or 3D in
// it takes the tap, and the tick is the row's state. Else the row opens its run.
function runRow(r) {
  const v = runVerdict(r), [state, chip] = runMarkPair(r, true), others = Array.isArray(chip), why = runWhy(r), j = runJ(r), end = (r.curve || []).at(-1), at = RUNS_UI.picked.findIndex(p => p.id === r.id), choosing = RUNS_UI.choosing, key = RUNS_UI.by.key;
  const cell = (cls, ...kids) => h("td", { class: cls, role: "cell" }, kids), name = runCalled(r);
  const ids = r.copies && r.copies.length ? "같은 실행의 다른 사본 포함:\n" + runIds(r).join("\n") : r.id;
  const box = h("input", { type: "checkbox", "data-f": r.id + "|pick", "aria-label": `${name} 비교에 담기`,
    checked: at >= 0, disabled: at < 0 && RUNS_UI.picked.length >= RUNS_PICK_MAX, onchange: choosing ? null : () => runsPick(r.id) });
  const vol = runVolumeTold(r), figure = () => h("span", { class: "j" }, vol ? h("span", { class: "vol num" }, vol + " ") : null, h("span", { class: "jn" }, "J/J0 "), ofDesign(r) ? h("span", { class: "sr" }, "0/1 설계 ") : null,
    h("span", { class: "v num" + (v === "result" ? "" : " no"), title: !ofDesign(r) ? STEP_TITLE : `${jWhat(r)}입니다. ${J0_TITLE}` + (end && end.j_ratio.toFixed(3) !== j.toFixed(3) ? ` 곡선은 자르기 전 중간 밀도의 값이라 ${end.j_ratio.toFixed(3)}에서 끝납니다.` : "") }, j.toFixed(3)),
    ofDesign(r) ? null : h("span", { class: "step" }, "마지막 반복"));
  const { time: ofTime, cost: ofCost } = runSpan(r);
  const partSays = r.chain ? `${r.resumed_from}\n앞 실행을 이어 갔습니다. 반복은 처음부터 세고, 시간과 비용은 이 부분만의 값입니다.` : null;
  const prep = ofTime ? h("span", { class: "sub", title: partSays || "계산 시간의 기록이 없어 컨테이너를 준비한 시간까지 셉니다." }, " " + ofTime) : null;
  const usd = ofCost ? h("span", { class: "sub", title: partSays }, " " + ofCost) : null;
  const by = key === "j" ? j == null ? null : figure() : key === "usd" ? isNum(r.batch_usd) ? [`${fmtMoney(r.batch_usd)} USD`, usd] : "비용 기록 없음"
    : key === "secs" ? isNum(r.seconds) ? [fmtSecs(r.seconds), prep] : "시간 기록 없음" : runWhen(r);
  return h("tr", { class: "opens runs-row" + (at >= 0 ? " on" : ""), role: "row", "data-id": r.id,
    onclick: e => { if (choosing) runsPick(r.id); else if (!e.target.closest("button, input, label")) openRun(r); } },
    cell("pick", choosing ? box : h("label", null, box)),
    cell("state", state),
    h("th", { class: "what", role: "rowheader", scope: "row", "aria-label": runHeard(r) },
      runsLine(choosing ? h("span", { class: "ttl" }, runNamed(r)) : h("button", { type: "button", class: "ttl", "data-f": r.id + "|open", "aria-label": runHeard(r, true), onclick: () => openRun(r) }, runNamed(r)), by,
        RUNS_UI.best.has(r.id) ? h("span", { class: "runs-low", title: "문제, h, 부피, J0가 같고 FEM으로 확인한 실행 가운데 J/J0가 가장 낮습니다." }, "최저") : null,
        r.editor ? h("span", { class: "vbadge ed", title: EDITOR_TITLE }, "편집기") : null, flagBadges(r), others ? null : chip),
      h("div", { class: "l2" + (r.refused ? " refused" : "") }, h("span", { class: "dir", title: ids }, runName(r)), others ? chip : null, why ? h("span", { class: "why", title: r.refused || r.error_tail || why }, why) : null,
        isNum(r.seconds) ? h("span", { class: "took" }, `${fmtSecs(r.seconds)} 걸림${ofTime ? `(${ofTime})` : ""}`) : null)),
    cell("spark" + (v === "result" ? "" : " no"), j != null && !end ? null : h("span", { class: "drawn" }, spark(runCurve(r), { result: v === "result", of: runHeard(r), f: r.id + "|curve", w: sparkWidth() }),
      isNum(r.iterations) && (r.curve || []).length > 1 ? h("span", { class: "len num" }, `${r.iterations}회`) : null),
      j == null ? null : figure()),
    cell("dev", h("span", { title: device(r) }, r.source === "local" ? "로컬 · " : null, device(r))),
    cell("r num at", runWhen(r)),
    cell("r num secs", fmtSecs(r.seconds), prep && prep.cloneNode(true)),
    cell("r num cost", fmtMoney(r.batch_usd), usd && usd.cloneNode(true)),
    cell("d3", choosing ? null : run3dButton(r)), cell("go", chevron()));
}
// Everything a row shows or opens, in one string: a row whose string is the same stays as it is. What is picked is
// not in it: runsTicks() keeps that current in the rows that stand there.
const rowSig = (r, inFold = false) => [runSig(r), inFold, RUNS_UI.choosing, RUNS_UI.by.key, RUNS_UI.best.has(r.id), runVolumeTold(r), RUNS_UI.spark].join("\n");
function runsTicks(p) {
  const full = RUNS_UI.picked.length >= RUNS_PICK_MAX, on = new Set(RUNS_UI.picked.map(x => x.id));
  for (const row of p.table.querySelectorAll("tr[data-id]")) {
    const box = row.querySelector("input"), mine = on.has(row.dataset.id);
    if (row.classList.contains("on") !== mine) row.classList.toggle("on", mine);
    if (box.checked !== mine) box.checked = mine;
    if (box.disabled !== (full && !mine)) box.disabled = full && !mine;
  }
}
// A row's first line: the name and its marks, and, where the columns are folded (runs.css), the value the list is
// ordered by at its end, with its unit.
const runsLine = (name, by, ...marks) => h("div", { class: "l0" }, h("div", { class: "l1" }, name, marks), h("div", { class: "by num" }, by));
// Neighbours in the list take one row that opens, when there is nothing to compare in them: a run with a J/J0, a
// curve, a design or a flag of its own keeps its row. Tests join whatever their name and outcome (a log of checks is
// no list of designs), other runs with the same name and outcome.
// -> [{key, runs, tests}]; key: the run's id, or a name for the fold that stays when a newer run joins it.
const isTest = r => r.kind === "tests" || r.task === "tests";
function runsFold(rs) {
  const out = [];
  for (const r of rs) {
    const bare = runJ(r) == null && !(r.curve || []).length && !r.design, tests = isTest(r), last = out[out.length - 1];
    const like = !bare ? null : tests && !flagged(r) ? "tests" : [runTitle(r), ...runStates(r), ...NOT_RESULT_FLAGS.map(k => r[k] === true)].join("|");
    if (like && last && last.like === like) last.runs.push(r); else out.push({ like, runs: [r], tests });
  }
  return out.map(({ runs, tests }) => ({ key: runs.length > 1 ? "fold|" + runs[runs.length - 1].id : runs[0].id, runs, tests }));
}
// A fold in words, in every view that shows one: {title: "테스트 12회", note: "실패 9", worst: the run whose state marks it}.
// No failure is said only where every run has an exit record. Other runs share their outcome: their note is why they ended.
const FOLD_WORST = ["refused", "failed", "aborted", "unconverged", "running", "unknown", "ended", "result"];
function foldTold(runs) {
  const at = r => FOLD_WORST.indexOf(runVerdict(r)), worst = runs.reduce((a, r) => at(r) < at(a) ? r : a);
  if (!runs.every(isTest)) return { title: `${runTitle(runs[0])} ${runs.length}회`, note: runsWhy(runs), worst };
  const bad = runs.filter(failed).length;
  return { title: `테스트 ${runs.length}회`, note: bad ? `실패 ${bad}` : runs.every(r => runStatus(r) === "ok") ? "실패 없음" : null, worst };
}
// Why the runs of a fold ended, the most frequent reason first, or null when none says: "제한 시간 130초
// 초과 3회, 다른 이유 1가지"; one reason they all share stands alone. Test runs share theirs whatever the number that failed.
function runsWhy(rs) {
  const n = new Map(), fails = rs.map(r => /^테스트 (\d+)개 실패/.exec(runWhy(r) || "")).filter(Boolean).map(m => Number(m[1]));
  const lo = Math.min(...fails), hi = Math.max(...fails), tests = `테스트 ${lo === hi ? lo : `${lo}~${hi}`}개 실패`;
  for (const w of rs.map(runWhy)) if (w) { const k = /^테스트 \d+개 실패/.test(w) ? tests : w; n.set(k, (n.get(k) || 0) + 1); }
  const all = [...n].sort((a, b) => b[1] - a[1]);
  if (!all.length) return null;
  return all[0][1] === rs.length ? all[0][0] : `${all[0][0]} ${all[0][1]}회` + (all.length > 1 ? `, 다른 이유 ${all.length - 1}가지` : "");
}
// What several runs cost together: a batch is billed once, however many of its cases are among them.
function runsCost(rs) {
  const by = new Map(rs.filter(r => isNum(r.batch_usd)).map(r => [r.out_dir, r.batch_usd]));
  return by.size ? [...by.values()].reduce((a, v) => a + v, 0) : null;
}
// For how many runs that sum stands: "합계" when it is exactly these, "3건 합계" when a batch's price covers others
// too or a run has no cost on record; null without a cost.
function runsCostOf(rs) {
  const by = new Map();
  for (const r of rs) if (isNum(r.batch_usd)) { const b = by.get(r.out_dir) || { mine: 0, of: r.batch_cases || 0 }; b.mine++; by.set(r.out_dir, b); }
  if (!by.size) return null;
  const all = [...by.values()], exact = rs.every(r => isNum(r.batch_usd)) && all.every(b => b.of <= b.mine);
  return exact ? "합계" : `${all.reduce((a, b) => a + Math.max(b.of, b.mine), 0)}건 합계`;
}
// The rows of a group for keptRows(): the run's own, or the fold's and, while it is open, those of its runs.
function runsGroup({ key, runs }) {
  if (runs.length === 1) return [{ key: runs[0].id, sig: rowSig(runs[0]), build: () => runRow(runs[0]) }];
  const open = RUNS_UI.open.has(key);
  return [{ key, sig: [open, JSON.stringify(RUNS_UI.by), ...runs.map(runSig)].join("\n"), build: () => runsFoldRow(key, runs) },
    ...(open ? runs.map(r => ({ key: r.id, sig: rowSig(r, true), build: () => { const row = runRow(r); row.classList.add("in"); return row; } })) : [])];
}
function runsFoldRow(id, runs) {
  const { title, note, worst } = foldTold(runs), r = runs[0], open = RUNS_UI.open.has(id), names = [...new Set(runs.map(runName))], usd = runsCost(runs), covers = usd == null ? null : h("span", { class: "sub" }, runsCostOf(runs));
  const heard = [title, runs.every(isTest) ? note : null, runStateWords(worst)].filter(Boolean).join(", ");
  // ordered by time the fold stands where its first run belongs, so that run's time is its value
  const secs = RUNS_UI.by.key === "secs" && isNum(r.seconds) ? [fmtSecs(r.seconds), h("span", { class: "sub" }, RUNS_UI.by.dir < 0 ? " 최장" : " 최단")] : null;
  const toggle = () => { open ? RUNS_UI.open.delete(id) : RUNS_UI.open.add(id); renderRuns(); };
  const cell = (cls, ...kids) => h("td", { class: cls, role: "cell" }, kids);
  return h("tr", { class: "opens runs-row fold" + (open ? " open" : ""), role: "row", onclick: e => { if (!e.target.closest("button")) toggle(); } },
    cell("pick", chevron("down")), cell("state", runMarkPair(worst, true)[0]),
    h("th", { class: "what", role: "rowheader", scope: "row", "aria-label": heard }, runsLine(h("button", { type: "button", class: "ttl", "data-f": id, "aria-label": heard, "aria-expanded": String(open), onclick: toggle }, h("span", { class: "run-id", title }, h("b", null, title))),
      { at: () => runWhen(r), usd: () => usd == null ? "비용 기록 없음" : [`${fmtMoney(usd)} USD`, covers.cloneNode(true)], secs: () => secs || "시간 기록 없음" }[RUNS_UI.by.key]?.(), flagBadges(worst)),
      h("div", { class: "l2", title: names.join("\n") }, h("span", { class: "num" }, note || names.slice(0, 3).join(", ") + (names.length > 3 ? ` 외 ${names.length - 3}개` : "")))),
    cell("spark no"), cell("dev"), cell("r num at", runWhen(r)), cell("r num secs", secs && secs.map(x => x.cloneNode ? x.cloneNode(true) : x)),
    cell("r num cost", fmtMoney(usd), covers), cell("d3"), cell("go", chevron("down")));
}
// Problem-editor runs (`editor: true`: a path segment starts `editor-`) are kept apart from the
// research runs: their own group in the run list, and never in the research counts or 이상 여부.
const isEditorRun = r => r.editor === true;
function runGroups(rs) {
  return { research: rs.filter(r => !isEditorRun(r)), editor: rs.filter(isEditorRun) };
}
const lastDay = rs => rs.filter(r => { const t = runAt(r); return t && Date.now() - Date.parse(t.at) < DAY; });
// What began in the last day, beside the heading; "" when nothing did: a 0 would read as the list's own count.
const dayCounts = rs => { const d = lastDay(rs); return d.length ? `지난 24시간 ${d.length}건, 실패 ${d.filter(failed).length}건` : ""; };

// ---- the list's choices: search, filters, order, runs picked to compare --------------------------------
const RUNS_PAGE = 30, RUNS_PICK_MAX = 4;
const RUN_DIMS = { state: "상태", problem: "문제", place: "장소" };
const RUN_PLACES = { local: "로컬", modal: "Modal" };
// What the list can be ordered by -> [value, the direction a first click gives, the group that comes
// first either way]: the last step's J/J0 stays below every design's.
const RUN_KEYS = { at: [r => Date.parse((runAt(r) || {}).at) || null, -1], j: [r => runJ(r), 1, r => ofDesign(r) ? 0 : 1], secs: [r => r.seconds, -1], usd: [r => r.batch_usd, -1] };
const RUN_ORDERS = { at: ["최신순", "오래된 순"], j: ["J/J0 높은 순", "J/J0 낮은 순"], secs: ["오래 걸린 순", "짧게 걸린 순"], usd: ["추정 비용 큰 순", "추정 비용 작은 순"] };  // [falling, rising]
function runTrait(r, dim) {
  if (dim === "place") return r.source === "local" ? "local" : "modal";
  return r.example || (r.kind === "tests" ? "테스트" : "기타");
}
// A run is found under each of its states.
const runTraits = (r, dim) => dim === "state" ? runStates(r) : [runTrait(r, dim)];
const runTraitWord = (dim, v) => dim === "state" ? RUN_ST[v][3] : dim === "place" ? RUN_PLACES[v] : v;
// What the search looks through, made once for each record.
const RUN_TEXTS = new WeakMap();
function runText(r) {
  if (!RUN_TEXTS.has(r)) RUN_TEXTS.set(r, [runTitle(r), r.out_dir, r.case, device(r), runWhy(r), r.error_tail, runStateWords(r), ...(r.args || [])].join(" ").toLowerCase());
  return RUN_TEXTS.get(r);
}
// Whether a run holds every word of `q`: the one test of the search here and of the palette (palette.js).
const runSays = (r, q) => { const text = runText(r); return q.toLowerCase().split(/\s+/).every(w => text.includes(w)); };
// Whether the run passes the search and every filter; `skip` leaves one filter out (its own counts).
function runMatches(r, f, skip = null) {
  for (const dim of Object.keys(RUN_DIMS)) if (dim !== skip && f[dim].length && !runTraits(r, dim).some(v => f[dim].includes(v))) return false;
  return !f.q || runSays(r, f.q);
}
// [[value, count]] of one filter under the others, most first; a chosen value stays listed at 0.
function runCounts(rs, f, dim) {
  const n = new Map(f[dim].map(v => [v, 0]));
  for (const r of rs) if (runMatches(r, f, dim)) for (const v of runTraits(r, dim)) n.set(v, (n.get(v) || 0) + 1);
  return [...n].sort((a, b) => b[1] - a[1]);
}
function sortRuns(rs, { key, dir }) {  // runs without the value come last either way
  const [get, , group = () => 0] = RUN_KEYS[key];
  return rs.map(r => [get(r), r]).sort(([a, r], [b, q]) => isNum(a) && isNum(b) ? group(r) - group(q) || (a - b) * dir : isNum(b) - isNum(a)).map(x => x[1]);
}
// One entry per problem, h and allowed volume that has convergence curves, newest first: its runs, and the lowest
// J/J0 of a 0/1 design among its results alone (runVerdict "result"). J/J0 compares only under one J0, that of the
// newest result: `drawn` holds the runs under it, `otherJ0` counts the ones left out. `best` holds every run that
// reads the same at three decimals. A run whose volume is not on record stands with the runs of its J0.
const sameJ0 = (a, b) => isNum(a.J0) && isNum(b.J0) && b.J0 > 0 && Math.abs(a.J0 / b.J0 - 1) < 0.01;
function runsBest(rs) {
  const by = new Map(), all = rs.filter(r => r.example && (!r.task || r.task === "optimisation") && (r.curve || []).length > 1);
  for (const r of all) {
    const like = runVolume(r) ? r : all.find(q => runTitle(q) === runTitle(r) && runVolume(q) && sameJ0(q, r)) || r, key = runTitle(r) + "|" + (runVolume(like) || "");
    by.set(key, [...(by.get(key) || []), r]);
  }
  return [...by].map(([key, runs]) => {
    const done = sortRuns(runs.filter(r => runVerdict(r) === "result" && ofDesign(r) && isNum(runJ(r))), { key: "at", dir: -1 });
    const same = done.filter(r => r === done[0] || sameJ0(r, done[0])), drawn = done.length ? runs.filter(r => r === done[0] || sameJ0(r, done[0])) : runs;
    const low = same.length ? Math.min(...same.map(runJ)) : null;
    return { key, title: runTitle(runs[0]), runs, drawn, results: same, low, best: same.filter(r => runJ(r).toFixed(3) === low.toFixed(3)), otherJ0: runs.length - drawn.length };
  });
}
// What the browser remembers, checked: storage may hold anything.
function savedChoice(f = pref("runs.filter", {}), s = pref("runs.sort", {})) {
  const list = (v, ok = () => true) => Array.isArray(v) ? v.filter(x => typeof x === "string" && ok(x)) : [];
  return { q: "", state: list(f.state, v => Object.hasOwn(RUN_ST, v)), problem: list(f.problem), place: list(f.place, v => Object.hasOwn(RUN_PLACES, v)),
    sort: Object.hasOwn(RUN_KEYS, s.key) && (s.dir === 1 || s.dir === -1) ? { key: s.key, dir: s.dir } : { key: "at", dir: -1 } };
}
const RUNS_UI = { ...savedChoice(), picked: [], called: new Map(), choosing: false, lost: null, gone: null, open: new Set(), best: new Set(), all: false, parts: null, drawn: null, tools: null, by: { key: "at", dir: -1 } };
// The tools the list has use for: search and filters over more than 8 runs or while one is active, an order from 2 runs
// on, comparing from 2 runs with a curve. What was shown once (`had`) stays for the life of the page.
const RUNS_FEW = 8;
const runsComparable = r => (r.curve || []).length > 1;
function runsTools(all, { q, state, problem, place, picked, choosing }, had = null) {
  const active = !!q || [state, problem, place].some(v => v.length), kept = had || {};
  return { find: !!kept.find || all.length > RUNS_FEW || (all.length > 0 && active), sort: !!kept.sort || all.length > 1,
    pick: !!kept.pick || all.filter(runsComparable).length > 1 || (all.length > 1 && (picked.length > 0 || choosing)) };
}
// Whether any run has a value to be ordered by; the order the list is in: the chosen one, else the newest first.
const runsHave = (all, key) => key === "at" || all.some(r => isNum(RUN_KEYS[key][0](r)));
const runsBy = (all, sort) => runsHave(all, sort.key) ? sort : { key: "at", dir: -1 };
// The search, the filters, the order and the picks live in the view's history entry: reload and Back bring
// them back, and the address stays short.
function runsKeep() {
  if (VIEW !== "runs") return;
  const { q, state, problem, place, sort, picked, choosing, all } = RUNS_UI, now = { q, state, problem, place, sort, picked, choosing, all };
  // an untouched list keeps nothing: an entry without choices is the plain list (viewentry below)
  if (JSON.stringify(now) !== JSON.stringify(viewKept("runs") || runsKept(null))) viewKeep("runs", now);
}
// The kept choices, checked like the stored ones: an entry may come from an older page.
function runsKept(keep) {
  const k = keep || {}, text = v => typeof v === "string" ? v : "", ok = p => p && typeof p.id === "string" && [0, 1, 2, 3].includes(p.slot);
  const picked = (Array.isArray(k.picked) ? k.picked.filter(ok) : []).filter((p, i, all) => all.findIndex(x => x.slot === p.slot || x.id === p.id) === i);
  const { state, problem, place, sort } = savedChoice(k, k.sort || {});
  return { q: text(k.q), state, problem, place, sort, picked: picked.map(({ id, slot }) => ({ id, slot })), choosing: k.choosing === true, all: k.all === true };
}
let runsFirst = true;  // the page's first entry, when it keeps nothing, starts with what the browser remembers
addEventListener("viewentry", ({ detail: { view, keep } }) => {
  const first = runsFirst;
  runsFirst = false;
  if (view !== "runs" || (first && !keep.runs)) return;
  Object.assign(RUNS_UI, runsKept(keep.runs));
  const box = document.querySelector("#runs .search input");
  if (box) box.value = RUNS_UI.q;
  if (D.runs) renderRuns();
});
new MutationObserver(runsKeep).observe(document.body, { attributeFilter: ["data-tab"] });  // a new entry of this view starts with what it shows
function runsChoose(change) {
  Object.assign(RUNS_UI, change, { all: false, lost: null, gone: null });
  setPref("runs.filter", { state: RUNS_UI.state, problem: RUNS_UI.problem, place: RUNS_UI.place });
  setPref("runs.sort", RUNS_UI.sort);
  renderRuns();
  if (!("sort" in change)) runsSay();
}
// How many runs are left, for whoever does not see the list change.
function runsSay() {
  const { research: rs, editor } = runGroups((D.runs && D.runs.runs) || []), of = list => list.filter(r => runMatches(r, RUNS_UI)).length, n = of(rs), ed = of(editor);
  if (!RUNS_UI.q && Object.keys(RUN_DIMS).every(dim => !RUNS_UI[dim].length)) said(`${n}건 모두`);
  else said((n || ed ? `${rs.length}건 중 ${n}건` : "찾는 실행이 없습니다") + (ed ? `, 편집기 실행 ${ed}건` : ""));
}
function runsToggle(dim, v) {
  const on = RUNS_UI[dim];
  runsChoose({ [dim]: on.includes(v) ? on.filter(x => x !== v) : [...on, v] });
}
function runsClear() {
  const box = document.querySelector("#runs .search input");
  if (box) box.value = "";
  runsChoose({ q: "", state: [], problem: [], place: [] });
}
// The runs whose record holds `q`, and nothing else in the way: another view's way into this list.
function runsFind(q) {
  goTo("runs");
  runsClear();
  const box = document.querySelector("#runs .search input");
  if (box) box.value = q;
  runsChoose({ q });
}
function runsSortBy(key) {
  const s = RUNS_UI.by;
  runsChoose({ sort: { key, dir: s.key === key ? -s.dir : RUN_KEYS[key][1] } });
}
// A picked run keeps its letter and colour (slot) while others come and go.
function runsPick(id) {
  const p = RUNS_UI.picked, on = p.some(x => x.id === id);
  if (!on && p.length >= RUNS_PICK_MAX) { toast(`${RUNS_PICK_MAX}건까지 비교할 수 있습니다.`); return; }
  const slot = [0, 1, 2, 3].find(k => !p.some(x => x.slot === k));
  RUNS_UI.picked = on ? p.filter(x => x.id !== id) : [...p, { id, slot }];
  RUNS_UI.gone = null;
  renderRuns();
}
// A phone's list has no ticks: this turns its rows into choices (runRow), and back. The picks stay.
function runsChoosing(on) {
  RUNS_UI.choosing = on;
  renderRuns();
}

// ---- drawing the list: the controls are built once, only what changed is drawn again ----------------------
const RUNS_COLS = [["pick", ""], ["state", "상태"], ["what", "실행"], ["spark", "J/J0", "j"], ["dev", "장치"], ["r at", "시작", "at"], ["r secs", "시간", "secs"], ["r cost", "추정 비용, USD", "usd"], ["d3", ""], ["go", ""]];
function runsHead(all) {
  return h("tr", { role: "row" }, RUNS_COLS.map(([cls, word, key]) => {
    const can = key && RUNS_UI.tools.sort && runsHave(all, key), on = can && RUNS_UI.by.key === key, up = RUNS_UI.by.dir === 1;
    return h("th", { class: cls, role: "columnheader", scope: "col", "aria-sort": on ? (up ? "ascending" : "descending") : null,
      "aria-label": cls === "pick" ? "비교에 담기" : cls === "d3" ? "3D 보기" : cls === "go" ? "열기" : null,
      title: cls === "spark" ? `숫자는 0/1 설계의 FEM 값입니다. 설계 값이 없는 실행은 마지막 반복의 값을 따로 표시하고, 정렬할 때 뒤에 둡니다. 곡선은 모두 같은 로그 눈금(${CURVE_FLOOR}~1)이고 가로줄은 ${CURVE_DECADES.join("과 ")}입니다. 너비는 반복 수와 상관없이 같습니다.` : null },
      can ? h("button", { type: "button", "data-f": "sort|" + key, onclick: () => runsSortBy(key) }, word, cls === "spark" ? h("span", { class: "scale" }, " · 로그 곡선") : null, on ? glyph(up ? "up" : "down", true) : null) : [word, cls === "spark" ? h("span", { class: "scale" }, " · 로그 곡선") : null]);
  }));
}
// ---- rows that keep their nodes (every long list of the page) ----
// Draws `items` [{key, sig, build}] as the children of `el`. A row whose `sig` is as before stays the very node it was,
// with its focus, so one record that changed costs one row. `slice`: a long list is drawn from the top, and what comes
// after so many new rows follows in slices, between which the page answers; a changed row that can be seen never
// waits for its slice. `after` runs when a slice has come.
const ROWS_SLICE = 20;
function keptRows(el, items, { slice = Infinity, after = null } = {}) {
  clearTimeout(el._later);
  const had = el._rows || new Map(), now = new Map(), nodes = [];
  const seen = node => { const b = node.getBoundingClientRect(); return b.height > 0 && b.bottom > -innerHeight && b.top < 2 * innerHeight; };
  let room = slice, left = false;
  for (const { key, sig, build } of items) {
    let row = had.get(key), k = key;
    while (now.has(k)) { k += "'"; row = had.get(k); }  // two records under one name are two rows
    if (!row || row.sig !== sig) {
      if (room > 0 || (row && seen(row.node))) { row = { sig, node: build() }; room--; }
      else { left = true; if (!row) continue; }
    }
    now.set(k, row);
    nodes.push(row.node);
  }
  el._rows = now;
  const stay = new Set(nodes);
  for (const n of [...el.childNodes]) if (!stay.has(n)) n.remove();
  let at = el.firstChild;
  for (const n of nodes) if (n === at) at = at.nextSibling; else el.insertBefore(n, at);
  if (left) el._later = setTimeout(() => { keepFocus(el, () => keptRows(el, items, { slice, after })); if (after) after(); });
}
// ---- the keyboard in a list of runs (지출 has one, too) ----
const runsShown = el => el && el.getClientRects().length ? el : null;
// What a row holds: its name, its tick, its 3D view.
const RUNS_STOPS = [".ttl, tbody .c-run button, .rest [data-f=rest]", "input", "button.way3d"];
// ↑ and ↓ go from row to row and stay on the same kind of control; above the first name lies `home()`, the search box.
// Tab still reaches everything.
function runsArrows(table, home) {
  table.addEventListener("keydown", e => {
    const step = { ArrowUp: -1, ArrowDown: 1 }[e.key], kind = step && !e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey && RUNS_STOPS.find(q => e.target.matches(q));
    if (!kind || !e.target.closest("tbody")) return;
    const all = [...table.querySelectorAll(kind)].filter(runsShown), i = all.indexOf(e.target) + step;
    e.preventDefault();
    const to = i < 0 ? kind === RUNS_STOPS[0] && home() : all[i];
    if (to) to.focus();
  });
}
// Where the focus goes when the pressed control goes away with what it removed: the search box. On touch, where that
// would bring up the keyboard, the button beside it. A list too short for a search: its first run.
const runsHome = () => { const p = RUNS_UI.parts, box = p.search.querySelector("input"); return (matchMedia("(pointer: coarse)").matches ? runsShown(p.more) || runsShown(p.menus.state.box.querySelector("summary")) : runsShown(box)) || runsShown(p.table.querySelector(".ttl")) || box; };
// After a redraw of the list: the name in the row that stands there now (the first new one), else the search box.
const runsNear = near => { const row = near && near.closest("tbody tr"); return row ? row.querySelector(RUNS_STOPS[0]) || near : runsHome(); };
function runsMenu(dim) {
  const list = h("div", { class: "runs-opts layer", role: "group", "aria-label": RUN_DIMS[dim] });
  const box = h("details", { class: "runs-menu" }, h("summary", { class: "btn" }, RUN_DIMS[dim], chevron("down")), list);
  box.addEventListener("keydown", e => {
    if (e.key !== "Escape" || !box.open) return;
    e.stopPropagation();
    box.open = false;
    box.querySelector("summary").focus();
  });
  return { box, list };
}
// A press beside an open menu closes it and does nothing else: no run under it opens. Another menu's button is
// let through, so one press changes menus; so is the keyboard (detail 0), which acts where its focus is.
document.addEventListener("click", e => {
  const open = [...document.querySelectorAll("details.runs-menu[open]")].filter(d => !d.contains(e.target));
  for (const d of open) d.open = false;
  if (!open.length || !e.detail || e.target.closest(".runs-menu")) return;
  e.preventDefault();
  e.stopPropagation();
}, true);
// The keyboard leaves a menu by Tab: it closes, so that it never lies over what has the focus next. A pressed mouse
// button moves the focus too, and is the click's business above.
document.addEventListener("focusin", e => {
  if (e.target.matches(":focus-visible")) for (const d of document.querySelectorAll("details.runs-menu[open]")) if (!d.contains(e.target)) d.open = false;
});
function buildRuns() {
  const p = { quiet: h("div"), tokens: h("div", { class: "runs-tokens" }), head: h("thead", { role: "rowgroup" }), rows: h("tbody", { role: "rowgroup" }),
    rest: h("div", { class: "runs-rest" }), editor: h("tbody", { role: "rowgroup", "data-group": "editor" }), bar: h("div", { class: "compare-bar runs-bar", role: "region", "aria-label": "비교할 실행" }), menus: {} };
  for (const dim of Object.keys(RUN_DIMS)) p.menus[dim] = runsMenu(dim);
  p.select = h("select", { "aria-label": "정렬", onchange: e => runsChoose({ sort: { key: e.target.value, dir: RUN_KEYS[e.target.value][1] } }) },
    Object.keys(RUN_ORDERS).map(v => h("option", { value: v })));
  p.order = h("span", { class: "runs-order" }, p.select);
  p.choose = btn("비교", () => runsChoosing(!RUNS_UI.choosing), { icon: "compare", class: "runs-choose", "aria-pressed": "false" });
  // a phone keeps the filters behind one button; what is chosen in them stands below as tokens
  p.filters = h("div", { class: "runs-filters", id: "runs-filters" }, Object.values(p.menus).map(m => m.box));
  p.more = btn("필터", () => p.more.setAttribute("aria-expanded", String(p.filters.classList.toggle("open"))), { icon: "filter", class: "runs-more", "aria-expanded": "false", "aria-controls": "runs-filters" });
  p.table = h("table", { class: "tbl bleed runs-table", role: "table", "aria-label": "실행 목록" }, p.head, p.rows, p.editor);
  p.search = searchBox("이름, 인자, 이유로 찾기", RUNS_UI.q, q => runsChoose({ q }), () => [...p.table.querySelectorAll(".ttl")].filter(runsShown));
  runsArrows(p.table, () => runsShown(p.search.querySelector("input")));
  p.tools = h("div", { class: "toolbar runs-tools" }, p.search, p.more, p.choose, p.filters);
  p.root = [p.order, p.quiet, p.tools,
    p.tokens, h("div", { class: "card runs-list" }, p.table), p.bar];
  return p;
}
function drawRunsTools(p, rs, shown, all) {
  const { find, sort, pick } = RUNS_UI.tools, keys = Object.keys(RUN_KEYS).filter(k => runsHave(all, k));
  p.search.hidden = p.more.hidden = p.filters.hidden = !find;
  p.choose.hidden = !pick;
  p.tools.hidden = !find && !pick;
  p.tools.classList.toggle("no-find", !find);
  p.order.hidden = !sort || keys.length < 2;
  for (const [dim, { list, box }] of Object.entries(p.menus)) {
    box.classList.toggle("on", RUNS_UI[dim].length > 0);
    keepFocus(list, () => fill(list, runCounts(rs, RUNS_UI, dim).map(([v, n]) => h("label", null,
      h("input", { type: "checkbox", "data-f": dim + "|" + v, checked: RUNS_UI[dim].includes(v), onchange: () => runsToggle(dim, v) }),
      h("span", null, runTraitWord(dim, v)), " ", h("span", { class: "num muted" }, n)))), near => near || box.querySelector("summary"));
  }
  for (const o of p.select.options) o.hidden = o.disabled = !keys.includes(o.value);
  for (const o of p.select.options) fill(o, RUN_ORDERS[o.value][(o.value === RUNS_UI.by.key ? RUNS_UI.by.dir : RUN_KEYS[o.value][1]) < 0 ? 0 : 1]);
  p.select.value = RUNS_UI.by.key;
  p.more.classList.toggle("on", Object.keys(RUN_DIMS).some(dim => RUNS_UI[dim].length));
  const on = Object.keys(RUN_DIMS).flatMap(dim => RUNS_UI[dim].map(v => [dim, v]));
  keepFocus(p.tokens, () => fill(p.tokens, find && (on.length || RUNS_UI.q) ? [
    on.map(([dim, v]) => h("button", { type: "button", class: "btn runs-token", "data-f": `token|${dim}|${v}`, "aria-label": `${runTraitWord(dim, v)} 필터 지우기`, onclick: () => runsToggle(dim, v) }, runTraitWord(dim, v), glyph("close", true))),
    on.length ? btn("모두 지우기", runsClear, { quiet: true }) : null,
    h("span", { class: "num muted" }, `${rs.length}건 중 ${shown}건`)] : null), near => near || runsHome());
}
// A run's folder in little room: the folders above it give way first, its own name last.
function runsShort(r) {
  const name = runName(r), at = name.lastIndexOf("/") + 1;
  return h("span", { class: "name" }, at ? h("span", { class: "up" }, name.slice(0, at)) : null, h("span", null, name.slice(at)));
}
function drawRunsBar(p) {
  const all = D.runs.runs, picked = RUNS_UI.picked, choosing = RUNS_UI.choosing, need = 2 - picked.length;
  // the run taken out: the token beside it, else its own tick in the list, which may be far from the bar: a mouse
  // that emptied it does not move the page
  const had = document.activeElement, keys = had.matches(":focus-visible"), out = p.bar.contains(had) && /^out\|(.*)/s.exec(had.dataset.f || ""), id = out ? out[1] : RUNS_UI.last;
  const after = near => near && near.matches(".runs-token") ? near : [...p.bar.querySelectorAll(".runs-token")].pop() || near || (keys
    && ((id && runsShown(p.table.querySelector(`[data-f="${CSS.escape(id + "|pick")}"]`))) || runsShown(p.choose) || runsHome()));
  p.table.classList.toggle("choosing", choosing);
  p.choose.setAttribute("aria-pressed", String(choosing));
  keepFocus(p.bar, () => fill(p.bar, !picked.length && !choosing ? null : [
    h("div", { class: "who" }, picked.map(({ id, slot }) => { const r = all.find(x => x.id === id); return h("button", { type: "button", class: "btn runs-token runs-k" + slot, "data-f": "out|" + id, "aria-label": `${"ABCD"[slot]}, ${runCalled(r)} 비교에서 빼기`, title: runTitle(r), onclick: () => runsPick(id) }, runKey(slot), runsShort(r), glyph("close", true)); })),
    h("span", { class: "hint muted" }, need === 2 ? "비교할 실행을 두 건 고르세요." : need === 1 ? "한 건 더 고르면 비교할 수 있습니다." : picked.length === RUNS_PICK_MAX ? "4건까지 비교할 수 있습니다." : null),
    btn(picked.length ? "비우기" : "그만두기", () => { RUNS_UI.last = (picked[0] || {}).id; RUNS_UI.picked = []; runsChoosing(false); }, { quiet: true, "data-f": "bar|clear" }),
    btn("비교", () => openCompare(), { primary: true, disabled: picked.length < 2, "data-f": "bar|go" })]), after);
  p.bar.hidden = !picked.length && !choosing;
}
const runKey = slot => h("i", { class: "runs-key runs-k" + slot, "aria-hidden": "true" }, "ABCD"[slot]);
// A record in a few letters, its id and how often it changed, and a whole answer as those of its records: where they are
// equal, nothing changed. Each record is read once per answer, however often it is asked for.
const RUN_SIGS = new WeakMap(), RUN_LAST = new Map();  // record or list -> its letters; id -> {text, n} of its newest record
function runSig(r) {
  let sig = RUN_SIGS.get(r);
  if (sig !== undefined) return sig;
  if (Array.isArray(r)) sig = r.map(runSig).join("\n");
  else {
    const text = JSON.stringify(r), last = RUN_LAST.get(r.id), n = !last ? 0 : last.text === text ? last.n : last.n + 1;
    RUN_LAST.set(r.id, { text, n });
    sig = `${r.id}#${n}`;
  }
  RUN_SIGS.set(r, sig);
  return sig;
}
// The curves are one tab stop, the one with the data-f `f` or the first; the arrows move on.
function runsCurveStop(p, f) {
  const curves = [...p.table.querySelectorAll("svg.runs-curve")], stop = curves.find(s => s.dataset.f === f) || curves[0];
  for (const s of curves) { const t = s === stop ? "0" : "-1"; if (s.getAttribute("tabindex") !== t) s.setAttribute("tabindex", t); }
}
function renderRuns() {
  const none = !D.runs || !Array.isArray(D.runs.runs), wait = none && !FAILED.runs;
  fill($("runs-wait"), wait ? waitLine("runs") : null).hidden = !wait;
  $("runs").hidden = wait;
  if (none) {
    RUNS_UI.parts = null;
    renderRunsBest([]);
    if (wait) return;
    section("runs", "최근 실행", null, quiet("runs"));
    return;
  }
  const all = D.runs.runs, { research: rs, editor } = runGroups(all), gone = RUNS_UI.picked.filter(p => !all.some(r => r.id === p.id));
  if (gone.length) {  // a picked run whose record is no longer there leaves the comparison, not without a word
    RUNS_UI.picked = RUNS_UI.picked.filter(p => !gone.includes(p));
    RUNS_UI.gone = `목록에서 사라진 실행을 비교에서 뺐습니다: ${gone.map(p => RUNS_UI.called.get(p.id) || p.id).join(", ")}`;
  }
  RUNS_UI.called = new Map(RUNS_UI.picked.map(p => [p.id, runCalled(all.find(r => r.id === p.id))]));
  RUNS_UI.tools = runsTools(all, RUNS_UI, RUNS_UI.tools);
  RUNS_UI.by = runsBy(all, RUNS_UI.sort);
  let p = RUNS_UI.parts;
  if (!p || !p.table.isConnected) {
    p = RUNS_UI.parts = buildRuns();
    RUNS_UI.drawn = null;
    p.title = section("runs", "최근 실행", dayCounts(rs), p.root).childNodes[0];
  } else fill(p.title, ...secTitle("최근 실행", dayCounts(rs)).childNodes);
  const lost = new Set((D.runs.left_out || []).map(e => `${e.file}: ${e.why}`)), note = JSON.stringify([RUNS_UI.lost, RUNS_UI.gone, [...lost]]);
  if (p.noted !== note) {
    p.noted = note;
    keepFocus(p.quiet, () => fill(p.quiet, leftOut("runs", { only: line => lost.has(line), says: "해 이 목록에서 뺐습니다." }), RUNS_UI.lost ? quietNote(RUNS_UI.lost, { lost: true }) : null, RUNS_UI.gone ? quietNote(RUNS_UI.gone) : null), near => near || runsHome());
  }
  runsKeep();
  const media = D.media || !!FAILED.media;
  if (p.best !== runSig(all) || p.media !== media) { p.best = runSig(all); p.media = media; renderRunsBest(rs); }
  // the same answer and the same choices: nothing to draw, so a reader's place is never disturbed
  const now = runSig(all) + JSON.stringify([D.runs.left_out || null, RUNS_UI.q, RUNS_UI.state, RUNS_UI.problem, RUNS_UI.place, RUNS_UI.sort, RUNS_UI.picked, RUNS_UI.choosing, RUNS_UI.all, [...RUNS_UI.open]]);
  if (now === RUNS_UI.drawn) return;
  RUNS_UI.drawn = now;
  RUNS_UI.spark = sparkWidth();
  const hits = sortRuns(rs.filter(r => runMatches(r, RUNS_UI)), RUNS_UI.by), ed = sortRuns(editor.filter(r => runMatches(r, RUNS_UI)), RUNS_UI.by);
  const rows = RUNS_UI.q ? hits.map(r => ({ key: r.id, runs: [r] })) : runsFold(hits), cut = RUNS_UI.all ? rows.length : RUNS_PAGE, wide = { colspan: RUNS_COLS.length, role: "cell" };
  const left = D.runs.left_out || [], filters = Object.keys(RUN_DIMS).some(dim => RUNS_UI[dim].length);
  const bare = p.table.classList.contains("nil");  // the button of the empty list was pressed: back to the search
  p.table.className = `tbl bleed runs-table by-${RUNS_UI.by.key}` + (hits.length || ed.length ? "" : " nil") + (RUNS_UI.tools.pick || rows.some(g => g.runs.length > 1) ? "" : " nopick");
  const was = p.table.querySelector("svg.runs-curve[tabindex='0']"), curve = was && was.dataset.f, read = was && was === document.activeElement ? was._at : null;
  runsReadEnd();  // the curve that is read may be drawn over
  const one = (key, sig, build) => ({ key, sig: JSON.stringify(sig), build }), ticks = () => { const at = p.table.querySelector("svg.runs-curve[tabindex='0']"); runsTicks(p); runsCurveStop(p, at ? at.dataset.f : curve); };
  keepFocus(p.table, () => {
    keptRows(p.head, [one("head", [RUNS_UI.by, RUNS_UI.tools.sort, Object.keys(RUN_KEYS).map(k => runsHave(all, k))], () => runsHead(all))]);
    keptRows(p.rows, [...rows.slice(0, cut).flatMap(runsGroup),
      rows.length > cut ? one("rest", rows.slice(cut).reduce((a, g) => a + g.runs.length, 0), () => h("tr", { class: "rest", role: "row" }, h("td", wide, btn(`나머지 ${rows.slice(cut).reduce((a, g) => a + g.runs.length, 0)}건 보기`, () => { RUNS_UI.all = true; renderRuns(); }, { "data-f": "rest" })))) : null,
      hits.length || ed.length ? null : one("none", [all.length, filters, left.length], () => h("tr", { class: "rest", role: "row" }, h("td", wide, all.length
        ? filters ? emptyState("찾는 실행이 없습니다", "필터를 하나씩 지우거나 모두 지워 보세요.", btn("필터 모두 지우기", runsClear)) : emptyState("찾는 실행이 없습니다", null, btn("찾는 말 지우기", runsClear))
        : left.length ? emptyState("보여 줄 실행이 없습니다", "있는 실행 기록을 읽지 못했습니다.")
        : emptyState("실행 기록이 없습니다", "실행이 끝나면 다음 갱신 때 이 목록에 나타납니다.")))),
    ].filter(Boolean), { slice: ROWS_SLICE, after: ticks });
    keptRows(p.editor, ed.length ? [one("group", dayCounts(editor), () => h("tr", { class: "group", role: "row" }, h("td", wide, h("h3", { class: "sec-title" }, "편집기 ", h("span", { class: "muted num" }, dayCounts(editor))),
      h("span", { class: "muted" }, "연구 판정의 근거가 아니므로 위의 집계에 넣지 않습니다.")))), ...ed.map(r => ({ key: r.id, sig: rowSig(r), build: () => runRow(r) }))] : [], { slice: ROWS_SLICE, after: ticks });
    ticks();
  }, bare ? runsHome : runsNear);
  const here = document.activeElement;
  if (read != null && here._curve) runsRead(here, read);  // the reader goes on where the list was drawn over
  drawRunsTools(p, rs, hits.length, all);
  drawRunsBar(p);
}
// The figures stay, with each whose runs are the same.
const RUNS_TOPS = h("div", { class: "runs-tops" });
function runsTops(items) { keptRows(RUNS_TOPS, items); return RUNS_TOPS; }
// The view's first answer: each problem's lowest J/J0 among its results, over all its curves.
function renderRunsBest(rs) {
  const groups = runsBest(rs);
  RUNS_UI.best = new Set(groups.filter(g => g.best.length < g.results.length)  // a mark on every result says nothing
    .flatMap(g => g.best.map(r => r.id)));
  const box = $("runs-best"), top = groups.filter(g => g.best.length), none = groups.filter(g => !g.best.length);
  box.hidden = !groups.length;
  const newest = g => sortRuns(g.runs, { key: "at", dir: -1 })[0];
  const counts = g => {
    const n = new Map();
    for (const r of g.drawn) for (const v of runStates(r)) n.set(v, (n.get(v) || 0) + 1);
    return Object.keys(RUN_ST).filter(v => n.has(v)).sort((a, b) => (b === "result") - (a === "result")).map(v => `${RUN_ST[v][3]} ${n.get(v)}`.replaceAll(" ", "\u00a0")).concat(g.otherJ0 ? `J0가 다른 ${g.otherJ0}건 제외` : []);
  };
  // a problem's best run: its part, which opens in 3D, and beside it the figure and all curves, which open its record
  const figure = g => {
    const r = g.best[0], vol = groupVolume(g, groups), m = runPicture(r), d3 = r.design && mediaUrl(r.design.url) && !r.design.too_large;
    return h("div", { class: "runs-top" },
      m ? h("button", { type: "button", class: "runs-pic", "data-f": "pic|" + g.key, title: d3 ? "3D 보기" : "실행 기록", "aria-label": `${runHeard(r, true)}, ${d3 ? "3D 보기" : "실행 기록"}`, onclick: () => d3 ? open3d(r) : openRun(r) },
        m === "wait" ? h("span", { class: "skel" }) : partPicture(mediaUrl(m.url), m)) : null,
      h("button", { type: "button", class: "runs-first opens", "data-f": "best|" + g.key, onclick: () => openRun(r), title: g.title + "\nJ/J0가 가장 낮은 실행 열기" },
        runLabelShort(r), chevron(),
        h("span", { class: "headline" }, g.low.toFixed(3), " ", h("small", null, "최저 J/J0", vol ? ` · ${vol}` : null)),
        bestCurves(g), h("span", { class: "counts num" }, h("span", null, counts(g).join(" · ")), g === top[0] ? h("span", null, ` 로그 눈금, 가로줄 ${CURVE_DECADES.join("과 ")}`) : null)));  // said once
  };
  // what has no result yet is one line that opens
  keepFocus(box, () => fill(box, top.length ? runsTops(top.map(g => ({ key: g.key, sig: [g === top[0], groupVolume(g, groups), JSON.stringify(runPicture(g.best[0])), runSig(g.runs)].join("\n"), build: () => figure(g) }))) : null,
    none.length ? h("div", { class: "runs-none" + (RUNS_UI.none ? " open" : "") },
      h("button", { type: "button", class: "fold opens", "data-f": "best|none", "aria-expanded": String(!!RUNS_UI.none), onclick: () => { RUNS_UI.none = !RUNS_UI.none; renderRunsBest(rs); } },
        h("span", { class: "muted" }, `아직 결과 없음 ${none.length}가지`), chevron("down")), RUNS_UI.none ? none.map(g =>
      h("button", { type: "button", class: "one opens", "data-f": "best|" + g.key, title: g.title + "\n가장 최근 실행 열기", onclick: () => openRun(newest(g)) }, runLabelShort(newest(g)), h("span", { class: "muted num" }, [groupVolume(g, groups), ...counts(g)].filter(Boolean).join(", ")), chevron())) : null) : null));
}
// The picture of a run's own shape: its folder's design.png, or that of a copy of it. "wait" while the list of
// pictures is awaited, so that a figure keeps its place; null without one.
const PICTURES = { of: null, by: new Map() };
function runPicture(r) {
  if (!r.design) return null;
  if (!D.media) return FAILED.media ? null : "wait";
  if (PICTURES.of !== D.media) {
    const by = new Map();
    for (const p of D.media.projects || []) for (const x of p.runs || []) for (const m of x.items || [])
      if (m.kind === "design" && m.media === "image" && mediaUrl(m.url) && /(^|\/)design\.(png|jpe?g|webp)$/.test(m.path)) for (const c of [m, ...(m.copies || [])]) by.set(`${c.root}/${dirOf(c.path)}`, m);
    Object.assign(PICTURES, { of: D.media, by });
  }
  return PICTURES.by.get(`${r.root}/${dirOf(r.design.path)}`) || null;
}
// Problem and h alone: the problem's name is what gives way.
const runLabelShort = r => h("span", { class: "run-id", title: runTitle(r) }, h("b", null, r.example), runHeight(r));
// What tells a group from another one of its name: its volume, also when no record says it.
const groupVolume = (g, groups) => groups.some(q => q !== g && q.title === g.title) ? `부피\u00a0${runVolume(g.runs.find(runVolume) || {}) || "기록 없음"}` : null;
function bestCurves(g) {
  const W = 240, H = 56, far = Math.max(1, ...g.drawn.map(r => r.curve[r.curve.length - 1].iteration || 0));
  const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", class: "runs-lines", "aria-hidden": "true" });
  const y = v => H - 2 - curveHeight(v) * (H - 4);
  const path = r => r.curve.map((p, i) => (i ? "L" : "M") + ((p.iteration || 0) / far * W).toFixed(1) + " " + y(p.j_ratio).toFixed(1)).join("");
  const rank = r => g.best[0] === r ? 2 : 0;
  s.append(curveDecades(W, y),
    ...[...g.drawn].sort((a, b) => rank(a) - rank(b)).map(r => svg("path", { d: path(r), class: "line" + (rank(r) ? " low" : "") })));
  return s;
}

// ---- reading a small curve: iteration and J/J0 under the pointer or at the arrow keys -----------------
function runsRead(s, i) {
  runsReadEnd();
  const tip = $("tip"), pts = s._curve, b = s.getBoundingClientRect(), k = Math.max(0, Math.min(pts.length - 1, i));
  const x = k / (pts.length - 1);
  s._at = k;
  s.querySelector(".at").setAttribute("d", `M${x * s.viewBox.baseVal.width} 0V${s.viewBox.baseVal.height}`);
  curveSay(s, k);
  tip.textContent = curveWords(pts[k]);
  tip.style.left = b.left + x * b.width + "px"; tip.style.top = b.top + "px"; tip.style.display = "block";
}
function runsReadEnd() {
  $("tip").style.display = "none";
  for (const el of document.querySelectorAll("svg.runs-curve .at[d^=M]")) el.setAttribute("d", "");
}
const curveAt = e => { const s = e.target.closest && e.target.closest("svg.runs-curve"); return s && s._curve ? s : null; };
document.addEventListener("focusin", e => { const s = curveAt(e); if (s && s.matches(":focus-visible")) runsRead(s, s._curve.length - 1); });
document.addEventListener("focusout", e => { const s = curveAt(e); if (s) { runsReadEnd(); curveSay(s, s._curve.length - 1); } });
document.addEventListener("scroll", runsReadEnd, { passive: true });
document.addEventListener("keydown", e => {
  const s = curveAt(e), n = s && s._curve.length;
  if (!s) return;
  const step = { ArrowLeft: -1, ArrowRight: 1, PageUp: -10, PageDown: 10, Home: -n, End: n }[e.key];
  const row = { ArrowUp: -1, ArrowDown: 1 }[e.key];
  if (step) runsRead(s, (s._at ?? n - 1) + step);
  else if (row) {
    const all = [...s.closest("table").querySelectorAll("svg.runs-curve")], next = all[all.indexOf(s) + row];
    if (!next) return e.preventDefault();
    s.setAttribute("tabindex", "-1");
    next.setAttribute("tabindex", "0");
    next.focus();
  } else return;
  e.preventDefault();
});
command({ id: "runs.search", label: "실행 찾기", view: "runs", key: "/", run: () => { if (RUNS_UI.parts) (runsShown(RUNS_UI.parts.search.querySelector("input")) || runsHome()).focus(); } });
command({ id: "runs.rows", label: "이전, 다음 실행", view: "runs", key: ["ArrowUp", "ArrowDown"] });  // runsArrows
command({ id: "runs.read", label: "곡선의 값 읽기", view: "runs", key: ["ArrowLeft", "ArrowRight"] });
command({ id: "runs.compare", label: "고른 실행 비교", view: "runs", key: "c", run: () => RUNS_UI.picked.length > 1 ? openCompare() : toast(RUNS_UI.tools && RUNS_UI.tools.pick ? "비교할 실행을 두 건 이상 고르세요." : "수렴 곡선이 있는 실행이 두 건은 있어야 비교할 수 있습니다.") });
