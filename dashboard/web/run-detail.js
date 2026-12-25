// trabec research dashboard: one run in the side drawer, and two to four runs compared.
// A classic script of the page, loaded right after runs.js, whose words for a run it uses.
"use strict";

// ---- the words ---------------------------------------------------------------------------------------
// The verdict in a sentence or two: what happened, and whether the design counts as a result.
function runSay(r) {
  if (q4Refused(r)) return failureWords(r.refused, r).text;  // the study ran to its end; that is its answer
  const all = runStates(r), v = all[0], split = r.refused ? refusedText(r.refused, r.components) : null, last = () => `마지막 기록은 ${ago(r.written_at)}입니다.`;
  const limit = { max_iter: "반복 상한", max_seconds: "시간 상한", time: "시간 상한" }[r.stopped_by];
  // still going, or gone silent: what it holds now is no result, and nothing has ended
  if (v === "running") return r.stopped_by ? `최적화는 ${unconverged(r) ? `${limit ? limit + "에 걸려 " : ""}수렴하지 못했고` : "끝났고"}, FEM 확인은 아직 기록되지 않았습니다. 지금 값은 결과가 아닙니다.` : `아직 돌고 있습니다. ${last()} 지금 값은 결과가 아닙니다.`;
  if (v === "aborted") return `끝까지 가지 못하고 멈췄습니다.${unconverged(r) ? " 수렴하지도 못했습니다." : ""} ${last()} 결과가 아닙니다.`;
  const say = {
    refused: () => "FEM 확인에서 0/1 설계가 거부되었습니다." + (!split || split === r.refused ? "" : ` ${split.replace(/있음$/, "있습니다")}.`),
    failed: first => first ? runFailure(r).text : `실행도 ${runTimeout(r) != null || r.returncode == null ? runFailure(r).text : `오류로 끝났습니다(종료 코드 ${r.returncode}).`}`,
    unconverged: first => first ? limit ? `수렴하기 전에 ${limit}에 걸려 멈췄습니다.` : "수렴하지 않은 채 끝났습니다." : `${limit ? limit + "에 걸려 " : ""}수렴하지도 못했습니다.`,
  };
  if (say[v]) return [...all.map((k, i) => say[k](!i)), "결과가 아닙니다."].join(" ");
  if (v === "result") return "수렴했고, 0/1 설계가 FEM 확인을 통과했습니다.";
  // a record that is there and cannot be read is no missing one
  if ((r.unreadable || []).length) return `${r.unreadable.join(", ")}을 읽지 못해 이 실행의 설계가 결과인지 알 수 없습니다.`;
  if (v === "unknown") return "종료 기록이 없는 실행입니다. 결과인지 알 수 없습니다.";
  if (r.task === "measurement") return "측정이 끝났습니다." + (r.solver_converged === false ? " 방정식 풀이는 수렴하지 않았습니다." : "") + " 설계를 만든 실행이 아닙니다.";
  if (r.supplementary) return "실행은 끝났습니다. 설계는 끊어진 곳을 이어 붙인 보조 결과이며, 최적화가 낸 결과가 아닙니다.";
  if (r.synthetic) return "실행은 끝났습니다. 합성 데이터로 만든 설계라서 결과가 아닙니다.";
  if (r.unverified) return "실행은 끝났습니다. 대리모델만 거치고 FEM으로 확인하지 않아 결과가 아닙니다.";
  if (r.linked) return "실행은 끝났습니다. 설계 파일이 다른 곳을 가리키는 링크라서 확인된 형상인지 알 수 없습니다.";
  return r.design ? "실행은 끝났습니다. 이 설계를 FEM으로 확인한 기록이 없어 결과로 보지 않습니다." : "실행은 오류 없이 끝났습니다. 남긴 설계는 없습니다.";
}
// How much J/J0 still moved over the last tenth of the iterations, in percent; null without enough points.
function runTail(curve) {
  const pts = (curve || []).filter(p => p && isNum(p.j_ratio) && isNum(p.iteration)), last = pts[pts.length - 1];
  if (pts.length < 10) return null;
  const from = pts.findLast(p => p.iteration <= last.iteration * 0.9);
  return from && from.j_ratio > 0 ? (last.j_ratio / from.j_ratio - 1) * 100 : null;
}
// The command's flags: "--h 3 --live" -> {"--h": "3", "--live": "켬"}; a repeated flag keeps every value.
function runFlags(args) {
  const out = {}, a = (args || []).map(String);
  for (let i = 0; i < a.length; i++) {
    if (!a[i].startsWith("--")) continue;
    const [flag, inline] = a[i].split(/=(.*)/s), next = a[i + 1];
    const v = inline ?? (next != null && !/^--?[a-z]/i.test(next) ? a[++i] : "켬");
    out[flag] = out[flag] ? out[flag] + ", " + v : v;
  }
  return out;
}
// What an agent needs to look into a run that is no result: where its record lies, its state, the reason.
const runRecord = r => { const p = r.source === "modal" && r.out_dir ? `build/modal/${r.out_dir}/${r.case || "summary"}.json` : r.history; return p ? `${r.root}/${p}` : null; };
function runBrief(r) {
  const all = runStates(r), code = all.includes("failed") ? (r.returncode == null ? ", 종료 코드 없음" : `, 종료 코드 ${r.returncode}`) : "";
  return [`실행: ${runTitle(r).replaceAll("\u00a0", " ")} (${r.id})`, runRecord(r) ? `기록: ${runRecord(r)}` : null, `상태: ${all.map(v => RUN_ST[v][3]).join(", ")}${code}, 결과 아님`,
    runWhy(r) ? `이유: ${runWhy(r)}` : null, r.refused ? `거부 원문: ${r.refused}` : null, r.error_tail ? `로그 끝부분:\n${r.error_tail.trim()}` : null].filter(Boolean).join("\n");
}
const shellWord = a => /^[\w@%+=:,./-]+$/.test(a) ? a : "'" + a.replaceAll("'", "'\\''") + "'";
const runStop = r => { const by = r.converged_by || r.stopped_by; return by ? STOP[by] || by : null; };
// A continued run counts its iterations from the first part on, so its time and cost are the whole's too; where a part
// has none on record, they are its own and say so. (A row of the list and 지출 keep each part's own.)
const RUN_TIMES = ["", "", "두", "세", "네"];
const partsWord = (r, whole) => !r.chain ? "" : whole ? `, ${RUN_TIMES[r.chain.parts] ? RUN_TIMES[r.chain.parts] + " " : r.chain.parts}번에 나눠 실행` : ", 마지막 부분만";
function runTook(r) {
  const all = r.chain && r.chain.seconds;
  return isNum(all) ? fmtSecs(all) + partsWord(r, true) : isNum(r.seconds) ? fmtSecs(r.seconds) + (r.seconds_from === "wall" ? ", 준비 포함" : "") + partsWord(r, false) : null;
}
function runCost(r) {
  const all = r.chain && r.chain.usd, kind = on => on ? " (추정)" : " (청구)";
  if (isNum(all)) return `${fmtMoney(all)} USD${kind(r.chain.usd_estimate)}${partsWord(r, true)}`;
  return isNum(r.batch_usd) ? `${fmtMoney(r.batch_usd)} USD${kind(r.batch_usd_estimate)}${r.batch_cases > 1 ? `, ${r.batch_cases}건 합계` : ""}${partsWord(r, false)}` : null;
}
// The run this one continues, as a way there; its name alone when it is not in the list.
function runBefore(r, over) {
  if (!r.chain) return null;
  const prev = r.resumes && (runsKnown() || []).find(x => x.id === r.resumes);
  return prev ? btn(runName(prev), () => openRun(prev, { over }), { quiet: true, "aria-label": `${runHeard(prev, true)}, 앞 실행 열기` }) : "목록에 없음";
}

// ---- the chart: J/J0 over iterations ---------------------------------------------------------------------
// {lo, hi, ticks} of the J/J0 axis. Linear starts at 0; log runs between the 1-2-5 steps around the data.
function curveAxis(lo, hi, log) {
  if (!log) {
    const raw = hi / 4, mag = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].find(m => m * mag >= raw) * mag;
    const n = Math.ceil(hi / step - 1e-9);
    return { lo: 0, hi: n * step, ticks: Array.from({ length: n + 1 }, (_, i) => Number((i * step).toPrecision(6))) };
  }
  const steps = [];
  for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++) for (const m of [1, 2, 5]) steps.push(Number((m * 10 ** e).toPrecision(3)));
  const a = steps.findLastIndex(v => v <= lo * (1 + 1e-9)), b = steps.findIndex((v, i) => i > a && v >= hi * (1 - 1e-9));
  const all = steps.slice(a, b + 1), ticks = all.length > 8 ? all.filter(v => /^[0.]*1[0]*$/.test(String(v))) : all;
  return { lo: all[0], hi: all[all.length - 1], ticks };
}
// Heights for end letters: each at its line's end, pushed apart to `gap` and kept inside [top, bottom].
function spreadLabels(ys, gap, top, bottom) {
  const order = ys.map((y, i) => [y, i]).sort((a, b) => a[0] - b[0]), out = [];
  let at = -Infinity;
  for (const [y, i] of order) out[i] = at = Math.max(y, at + gap, top);
  let limit = bottom;
  for (const [, i] of order.reverse()) { out[i] = Math.min(out[i], limit); limit = out[i] - gap; }
  return out;
}
// The curves of `lines` [{r, slot}] in `host`, redrawn to the host's own width. onread(iteration | null)
// says where the reader points; a run that is no result is dashed.
function runChart(host, lines, onread) {
  const H = 280, L = 44, T = 12, B = 28, many = lines.length > 1, R = many ? 34 : 12;
  const data = lines.map(l => ({ ...l, pts: runCurve(l.r).filter(p => p && isNum(p.j_ratio) && isNum(p.iteration)) })).filter(l => l.pts.length > 1);
  const far = Math.max(1, ...data.map(l => l.pts[l.pts.length - 1].iteration)), stops = [...new Set(data.flatMap(l => l.pts.map(p => p.iteration)))].sort((a, b) => a - b);
  let log = pref("runs.log", true) === true, at = null, W = 0, mark = null, X = null, Y = null, el = null;
  const read = k => {
    at = k == null ? null : Math.max(0, Math.min(stops.length - 1, k));
    const it = at == null ? null : stops[at];
    if (mark) {
      mark.replaceChildren();
      if (it != null) {
        mark.append(svg("path", { d: `M${X(it)} ${T}V${H - B}`, class: "cross" }));
        for (const l of data) { const p = curvePoint(l.pts, it); if (p) mark.append(svg("rect", { x: X(p.iteration) - 4, y: Y(p.j_ratio) - 4, width: 8, height: 8, class: "dot runs-k" + l.slot })); }
      }
    }
    if (el) {
      const words = data.map(l => { const p = curvePoint(l.pts, it ?? far); return (many ? "ABCD"[l.slot] + " " : "") + (p ? p.j_ratio.toFixed(3) : "—"); }).join(", ");
      el.setAttribute("aria-valuenow", it ?? far);
      el.setAttribute("aria-valuetext", `${it ?? far}회, J/J0 ${words}`);
    }
    onread(it);
  };
  const draw = () => {
    const had = el && el === document.activeElement;
    const vals = data.flatMap(l => l.pts.map(p => p.j_ratio)).filter(v => !log || v > 0);
    const ax = curveAxis(Math.min(...vals), Math.max(...vals), log), f = log ? Math.log : v => v;
    X = v => L + v / far * (W - L - R);
    Y = v => T + (f(ax.hi) - f(Math.max(v, log ? ax.lo : 0))) / (f(ax.hi) - f(ax.lo)) * (H - T - B);
    el = svg("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "runs-chart", tabindex: 0, role: "slider", "aria-label": `${many ? lines.map(l => "ABCD"[l.slot]).join(", ") : runHeard(lines[0].r)} 수렴 곡선, 좌우 화살표로 읽기`, "aria-valuemin": 0, "aria-valuemax": far });
    const text = (x, y, anchor, t) => { const n = svg("text", { x, y, "text-anchor": anchor }); n.textContent = t; return n; };
    for (const v of ax.ticks) el.append(svg("path", { d: `M${L} ${Y(v)}H${W - R}`, class: v === ax.lo ? "axis" : "grid" }), text(L - 8, Y(v) + 4, "end", String(v)));
    const xs = curveAxis(0, far, false).ticks.filter(v => v <= far && Number.isInteger(v));
    for (const v of xs) {  // a label at the right edge ends there: never cut
      const edge = X(v) > W - 22;
      el.append(text(edge ? W : X(v), H - 8, v === 0 ? "start" : edge ? "end" : "middle", v === xs[xs.length - 1] ? v + "회" : String(v)));
    }
    const ends = data.map(l => l.pts[l.pts.length - 1]);
    data.forEach((l, i) => el.append(svg("path", { d: l.pts.map((p, j) => (j ? "L" : "M") + X(p.iteration).toFixed(1) + " " + Y(p.j_ratio).toFixed(1)).join(""),
      class: `line runs-k${l.slot}${runVerdict(l.r) === "result" ? "" : " no"}` }),
      svg("rect", { x: X(ends[i].iteration) - 4, y: Y(ends[i].j_ratio) - 4, width: 8, height: 8, class: "dot runs-k" + l.slot })));
    // a letter at each line's end: in the margin for the lines that reach it, above the mark otherwise
    const name = i => "ABCD"[data[i].slot], edge = data.map((l, i) => i).filter(i => X(ends[i].iteration) > W - R - 24);
    if (many) data.forEach((l, i) => { if (!edge.includes(i)) el.append(text(X(ends[i].iteration), Y(ends[i].j_ratio) - 10, "middle", name(i))); });
    if (many) spreadLabels(edge.map(i => Y(ends[i].j_ratio)), 16, T + 6, H - B - 4).forEach((y, k) => el.append(
      svg("path", { d: `M${X(ends[edge[k]].iteration) + 6} ${Y(ends[edge[k]].j_ratio)}L${W - R + 12} ${y}`, class: "lead" }), text(W - R + 16, y + 4, "start", name(edge[k]))));
    mark = svg("g", {});
    el.append(mark);
    el.addEventListener("blur", () => read(null));
    el.addEventListener("keydown", e => {
      const n = stops.length, step = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1, PageDown: -10, PageUp: 10, Home: -n, End: n }[e.key];
      if (!step) return;
      e.preventDefault();
      read((at ?? n - 1) + step);
    });
    fill(box, el);
    if (had) el.focus();
    read(at);
  };
  const box = h("div", { class: "plot" });
  readCurve(box, px => { const it = (px - box.getBoundingClientRect().left - L) / (W - L - R) * far; read(stops.reduce((m, v, i) => Math.abs(v - it) < Math.abs(stops[m] - it) ? i : m, 0)); }, () => read(null));
  fill(host, h("div", { class: "runs-scale" }, h("span", { class: "muted" }, "세로 J/J0, 가로 반복"),
    segmented("세로축", [["log", "로그"], ["lin", "선형"]], log ? "log" : "lin", v => { log = v === "log"; setPref("runs.log", log); draw(); })), box);
  const watch = new ResizeObserver(() => { const w = Math.round(box.clientWidth); if (w && w !== W) { W = w; draw(); } });
  watch.observe(box);
  return () => watch.disconnect();
}
// The curve's point at an iteration: the last one at or before it; null past the curve's end.
function curvePoint(pts, it) {
  return it > pts[pts.length - 1].iteration ? null : pts.findLast(p => p.iteration <= it) || null;
}

command({ id: "drawer.read", label: "곡선의 값 읽기", layer: "drawer", key: ["ArrowLeft", "ArrowRight"] });  // runChart

// ---- the drawer --------------------------------------------------------------------------------------------
let runDrawerEnd = null;  // stops the open chart's size watch
const runDrawerStop = () => { if (runDrawerEnd) runDrawerEnd(); runDrawerEnd = null; };
function runDrawer(title, body, at) {  // at: the layer's address, how it is drawn again, whether it is a step over another
  runDrawerStop();
  RUNS_UI.lost = null;
  openDrawer(title, body, () => { runDrawerStop(); $("drawer").classList.remove("runs-wide"); }, at);
  $("drawer").classList.add("runs-wide");
  if (document.activeElement === document.body) $("drawer-close").focus({ preventScroll: true });  // what had it was drawn over
}
// The addresses: `#run=<id>` and `#compare=<id>,<id>[,..]`. A run answers to the ids of its copies too.
const runsHash = (word, ids) => `#${word}=${ids.map(encodeURIComponent).join(",")}`;
function runsOfHash(hash, runs) {  // [run | null] per id of the address, a run once
  const got = hash.slice(hash.indexOf("=") + 1).split(",").map(s => { try { return decodeURIComponent(s); } catch (e) { return null; } })
    .map(id => runs.find(r => runIds(r).includes(id)) || null);
  return got.filter((r, i) => !r || got.indexOf(r) === i);
}
const runsKnown = () => D.runs && Array.isArray(D.runs.runs) ? D.runs.runs : null;
function runsLost(text) {  // the address is the view's again; the list says why
  RUNS_UI.lost = text;
  renderRuns();
  said(text);
  return false;
}
layerAddress(/^#run=/, hash => {
  const runs = runsKnown(), [r] = runs ? runsOfHash(hash, runs) : [];
  if (!runs) return null;
  if (!r) return runsLost("이 주소의 실행을 찾지 못했습니다. 지워졌거나 옮겨졌을 수 있습니다.");
  openRun(r);
});
layerAddress(/^#compare=/, hash => {
  const runs = runsKnown();
  if (!runs) return null;
  const all = runsOfHash(hash, runs), got = all.filter(Boolean).slice(0, RUNS_PICK_MAX);
  if (got.length < 2) return runsLost("이 주소의 실행 가운데 찾은 것이 2건이 안 되어 비교할 수 없습니다.");
  const same = got.length === RUNS_UI.picked.length && got.every(r => RUNS_UI.picked.some(p => runIds(r).includes(p.id)));
  if (!same) RUNS_UI.picked = got.map((r, slot) => ({ id: r.id, slot }));  // the bar and the letters follow the address
  renderRuns();
  openCompare(RUNS_UI.picked, all.length - got.length);
});
// The clipboard needs https or localhost; an http page copies the old way, from a field in the drawer so
// that it can take the focus. -> whether the text was copied
async function runCopy(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* below */ }
  const t = h("textarea", { readonly: true, class: "sr", tabindex: "-1", "aria-hidden": "true" }), had = document.activeElement;
  t.value = text;
  $("drawer-body").append(t);
  t.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
  t.remove();
  if (had) had.focus({ preventScroll: true });
  return ok;
}
async function copyRunText(text, el) {
  if (await runCopy(text)) { toast("복사했습니다"); return; }
  getSelection().selectAllChildren(el);
  toast("선택했습니다. Ctrl+C로 복사하세요.");
}
// The button beside the reason of a run that is no result, and what to do with what it copied.
function runBriefCopy(r) {
  const said = h("span", { class: "muted", role: "status" }), hand = h("div", { class: "hand" }), text = runBrief(r);
  return h("div", { class: "brief" }, btn("기록 복사", async () => {
    if (await runCopy(text)) { fill(said, "복사했습니다. 에이전트에 붙여 넣으세요."); return; }
    const pre = h("pre", { class: "sunken mono" }, text);
    fill(said, "아래 글을 Ctrl+C로 복사하세요.");
    fill(hand, pre);
    getSelection().selectAllChildren(pre);
  }, { icon: "copy", title: "경로, 상태, 이유를 한 번에 복사합니다" }), said, hand);
}
function runFacts(rows) {
  return h("dl", { class: "runs-facts" }, rows.filter(([, v]) => v != null && v !== "—").map(([k, v, wide]) => h("div", { class: wide ? "wide" : null }, h("dt", null, k), h("dd", { class: "num" }, v))));
}
// A confirmed design beside its reference, or null. `gain` is reference / design - 1 of the mean compliance, not of J.
function runGain(r) {
  if (runVerdict(r) !== "result" || !isNum(r.gain) || r.gain <= -1) return null;
  return `같은 질량의 참조 설계는 평균 컴플라이언스가 이 설계의 ${(1 + r.gain).toFixed(1)}배입니다.`;
}
// over: one step further in the drawer that shows a comparison; Back returns to it
function openRun(r, { over = false } = {}) {
  const result = runVerdict(r) === "result", [state, chip] = runMarkPair(r), own = runJ(r), tail = runTail(r.curve), curve = runCurve(r).filter(p => p && isNum(p.j_ratio)), end = curve.length ? curve[curve.length - 1] : null;
  const fig = h("b", { class: "headline big" + (result ? "" : " no") }), where = h("span", { class: "muted num" }), host = h("div");
  const read = it => {
    const p = it == null ? null : curvePoint(curve, it);
    fill(fig, (p ? p.j_ratio : own).toFixed(3));
    fill(where, p ? `J/J0, 반복 ${p.iteration}회` : "J/J0, " + jWhat(r));
  };
  const args = (r.args || []).map(String).map(shellWord).join(" "), cmd = h("code", { class: "mono" }, args);
  const record = r.source === "modal" ? runRecord(r) : null;
  const path = (k, v) => { if (!v) return null; const el = h("code", { class: "mono" }, v); return h("div", null, h("dt", null, k), h("dd", null, el, btn(`${k} 경로 복사`, () => copyRunText(v, el), { icon: "copy", iconOnly: true, quiet: true }))); };
  // the record's own words stand behind [원문]; open where they are all there is, absent where the sentence says them all
  const output = r.error_tail && runTimeout(r) == null && !(r.refused && r.error_tail.includes(r.refused)) ? r.error_tail : null;
  const raw = [r.refused, output].filter(Boolean);
  const pick = () => { const on = RUNS_UI.picked.some(p => p.id === r.id); return [on, on ? "비교에서 빼기" : "비교에 담기"]; };
  const next = h("span", { class: "acts", role: "status" });
  const picked = () => {  // what comes after the pick stands beside it
    const n = RUNS_UI.picked.length;
    fill(next, over || !pick()[0] ? null : n > 1 ? btn(`${n}건 비교`, () => openCompare()) : h("span", { class: "muted" }, "한 건 더 담으면 비교할 수 있습니다."));
  };
  const picker = btn(pick()[1], () => { runsPick(r.id); picker.textContent = pick()[1]; picked(); },
    { disabled: !pick()[0] && RUNS_UI.picked.length >= RUNS_PICK_MAX });
  picked();
  // the next step is the job list's own sentence for the same cause; a test run has no h to raise
  const v = runVerdict(r), words = v === "failed" ? runFailure(r) : v === "refused" || q4Refused(r) ? failureWords(r.refused || r.error_tail, r) : null;
  const vol = runVolumeTold(r), foot = t => t ? h("p", { class: "foot" }, t) : null;
  runDrawer(runLabel(r), h("div", { class: "runs-detail" },
    h("div", { class: "say" }, h("div", { class: "marks" }, state, r.editor ? h("span", { class: "vbadge ed", title: EDITOR_TITLE }, "편집기") : null, flagBadges(r), chip),
      h("p", null, runSay(r), words && words.next ? " " + words.next : null),
      own != null ? h("div", { class: "fig" }, fig, where, vol ? h("span", { class: "muted num" }, vol) : null) : null,
      own != null && end && ofDesign(r) && end.j_ratio.toFixed(3) !== own.toFixed(3) ? foot(`곡선은 0/1로 자르기 전 중간 밀도의 값이라 ${end.j_ratio.toFixed(3)}에서 끝납니다.`) : null, foot(runGain(r))),
    h("div", { class: "acts" }, way3d(r, { main: true }), curve.length > 1 && (over || !RUNS_UI.tools || RUNS_UI.tools.pick) ? [picker, next] : null,
      ["failed", "refused", "unconverged", "aborted"].includes(v) ? runBriefCopy(r) : null),
    raw.length ? h("details", { class: "raw", open: v === "failed" && !words.known }, h("summary", { "data-f": "raw" }, "원문"), raw.map(t => h("pre", { class: "sunken mono" }, t))) : null,
    curve.length > 1 ? host : null,
    runFacts([["멈춘 이유", runStop(r)], ["반복", r.iterations == null ? null : r.iterations + "회"],
      ["마지막 10% 구간의 변화", tail == null ? null : fmtPercent(tail, { digits: 1, signed: true })],
      ["부피", runVolume(r)], ["J0", isNum(r.J0) ? [r.J0.toPrecision(4), h("small", { class: "muted" }, ` ${J0_BLOCK}`)] : null, true], ["장치", `${RUN_PLACES[runTrait(r, "place")]}, ${device(r)}`],
      ["시간", runTook(r)], ["비용", runCost(r)], ["앞 실행", runBefore(r, over)], runAt(r) ? [(r.chain ? "마지막 부분 " : "") + runAt(r).word, fullTime(runAt(r).at)] : ["시작", null]]),
    args ? [h("div", { class: "runs-sub" }, h("h3", null, "인자"), btn("복사", () => copyRunText(args, cmd), { icon: "copy", quiet: true, "aria-label": "인자 복사" })), h("div", { class: "sunken cmd" }, cmd)] : null,
    h("div", { class: "runs-sub" }, h("h3", null, "파일")),
    h("dl", { class: "runs-paths" }, path("실행 기록", record), path("수렴 기록", r.history), path("설계", r.design && r.design.path), path("조건", r.scene && r.scene.path)),
    r.copies && r.copies.length ? h("p", { class: "foot" }, `같은 실행의 사본이 ${r.copies.length}개 더 있습니다: `, h("span", { class: "mono" }, r.copies.map(c => c.replace(/\/history\.json$/, "")).join(", "))) : null),
    { address: runsHash("run", [r.id]), over, again: () => openRun((runsKnown() || []).find(x => x.id === r.id) || r, { over }) });
  if (own != null) read(null);
  if (curve.length > 1) runDrawerEnd = runChart(host, [{ r, slot: result ? 0 : 3 }], read);  // grey unless it is a result, as in the list
}

// ---- comparing two to four runs ----------------------------------------------------------------------------
// [label, [text per run]] of every property; the flags of the commands follow the properties.
function compareRows(rs) {
  const flags = rs.map(r => runFlags(r.args)), of = (k, f) => [k, rs.map(r => f(r) ?? "—")];
  return [of("문제", runTitle), of("실행 이름", runName), of("J/J0", jWords),
     of("부피", runVolume), of(`J0, ${J0_BLOCK}`, r => isNum(r.J0) ? r.J0.toPrecision(4) : null),
    of("반복", r => r.iterations == null ? null : r.iterations + "회"), of("멈춘 이유", runWhy), of("장치", device), of("장소", r => RUN_PLACES[runTrait(r, "place")]),
    of("시간", runTook), of("비용", runCost),
    ...[...new Set(flags.flatMap(Object.keys))].map(k => [k, flags.map(f => f[k] ?? "—")])];
}
// Why the J/J0 of these runs cannot be ranked against each other, or null.
function compareCaveat(rs) {
  if (new Set(rs.map(runTitle)).size > 1) return "문제나 h가 달라 J/J0로 우열을 가릴 수 없습니다. 곡선의 모양만 비교하세요.";
  const volumes = [...new Set(rs.map(runVolume).filter(Boolean))];
  if (volumes.length > 1) return `쓸 수 있는 부피가 ${volumes.join(", ")}로 달라 J0도 다릅니다. J/J0로 우열을 가릴 수 없으니 곡선의 모양만 비교하세요.`;
  const j0 = rs.map(r => r.J0).filter(isNum), own = rs.filter(r => isNum(r.j_ratio));
  if (j0.length < rs.length || Math.max(...j0) / Math.min(...j0) > 1.01) return "J0가 다르거나 기록되지 않아 J/J0로 우열을 가릴 수 없습니다. 곡선의 모양만 비교하세요.";
  return own.some(ofDesign) && !own.every(ofDesign) ? "0/1 설계의 값과 마지막 반복의 값이 섞여 있어 그대로 우열을 가릴 수 없습니다. 곡선끼리 비교하세요." : null;
}
// A compared run's state, and 결과 아님 beside every state that does not say so itself.
const runMarks = (r, small = false, flags = !small) => [runMarkPair(r, small)[0], runOthers(r, small), flags ? flagBadges(r) : null, ["result", "unconverged", "refused", "aborted", "running"].includes(runVerdict(r)) ? null : mark("결과 아님", "warn", { small })];
// What differs, a column per run. The letters stay at the drawer's top; on a phone three or four runs leave no room
// for a column of names, so each name stands over its row. Never wider than the drawer. The roles outlive the grid.
function compareTable(lines, differs) {
  const row = (name, kids, mono) => h("tr", { role: "row" }, h("th", { role: "rowheader", scope: "row", class: mono ? "mono" : null }, name), kids);
  return h("table", { class: "tbl runs-diff" + (lines.length > 2 ? " many" : ""), role: "table", "aria-label": "다른 점", style: `--n:${lines.length}` },
    h("thead", { role: "rowgroup" }, h("tr", { role: "row" }, h("td", { role: "cell" }), lines.map(l => h("th", { role: "columnheader", scope: "col", "aria-label": "ABCD"[l.slot] }, runKey(l.slot))))),
    h("tbody", { role: "rowgroup" }, row("상태", lines.map(l => h("td", { role: "cell" }, h("div", { class: "marks" }, runMarks(l.r, true))))),
      differs.map(([k, v]) => row(k, v.map(x => h("td", { role: "cell", class: "num" }, x)), k.startsWith("--")))));
}
// picks: the runs with their letters, the list's own by default; missing: how many of an address were not found
function openCompare(picks = RUNS_UI.picked, missing = 0) {
  const lines = picks.map(p => ({ slot: p.slot, r: D.runs.runs.find(r => r.id === p.id) })).filter(l => l.r).sort((a, b) => a.slot - b.slot), rs = lines.map(l => l.r);
  const drawn = lines.filter(l => (l.r.curve || []).length > 1), host = h("div"), at = h("span", { class: "muted num" });
  const vals = lines.map(l => h("td", { class: "r num val" + (runVerdict(l.r) === "result" ? "" : " no") }));
  const vols = lines.map(l => runJ(l.r) == null ? null : runVolumeTold(l.r));
  const read = it => {
    fill(at, it == null ? "J/J0" : `J/J0, 반복 ${it}회`);
    lines.forEach((l, i) => {
      const c = runCurve(l.r), p = it != null && c.length > 1 ? curvePoint(c, it) : null, j = it == null ? runJ(l.r) : p && p.j_ratio;
      fill(vals[i], isNum(j) ? j.toFixed(3) : "—", h("span", { class: "of" }, [it == null && j != null ? ofDesign(l.r) ? "0/1 설계" : "마지막 반복" : null, vols[i]].filter(Boolean).join(", ")));
    });
  };
  const rows = compareRows(rs), differs = rows.filter(([, v]) => new Set(v).size > 1), same = rows.filter(([, v]) => new Set(v).size === 1 && v[0] !== "—");
  const caveat = compareCaveat(rs);
  runDrawer(`실행 ${lines.length}건 비교`, h("div", { class: "runs-detail" },
    missing > 0 ? h("p", { class: "runs-caveat" }, `이 주소의 실행 가운데 ${missing}건은 보이지 않습니다. 찾지 못했거나 4건을 넘었습니다.`) : null,
    caveat ? h("p", { class: "runs-caveat" }, caveat) : null,
    h("table", { class: "tbl bleed runs-legend" }, h("thead", null, h("tr", null, h("th", { colspan: 3 }, h("span", { class: "sr" }, "실행")), h("th", { class: "r val", scope: "col" }, at), h("th", { class: "go" }, h("span", { class: "sr" }, "열기")))),
      h("tbody", null, lines.map((l, i) => { const no = runVerdict(l.r) !== "result", go = () => openRun(l.r, { over: true }); return h("tr", { class: "opens", onclick: e => { if (!e.target.closest("button")) go(); } }, h("td", null, runKey(l.slot)),
        h("td", { class: "stroke" }, (l.r.curve || []).length > 1 ? h("i", { class: `runs-k${l.slot}${no ? " no" : ""}` }) : null),
        h("th", { scope: "row", "aria-label": `${"ABCD"[l.slot]}, ${runHeard(l.r)}` }, h("button", { type: "button", class: "runs-open", "aria-label": `${"ABCD"[l.slot]}, ${runHeard(l.r, true)}`, "data-f": l.r.id + "|legend", onclick: go }, runLabel(l.r)), h("div", { class: "marks" }, runMarks(l.r, true, true))), vals[i], h("td", { class: "go" }, chevron())); }))),
    drawn.length ? host : h("p", { class: "muted" }, "고른 실행에는 수렴 곡선이 없습니다."),
    drawn.length && lines.some(l => runVerdict(l.r) !== "result") ? h("p", { class: "foot" }, "점선은 결과가 아닌 실행입니다.") : null,
    drawn.some(l => ofDesign(l.r)) ? h("p", { class: "foot" }, "곡선은 0/1로 자르기 전 중간 밀도의 값이라 끝이 0/1 설계의 값과 다릅니다.") : null,
    h("div", { class: "runs-sub" }, h("h3", null, "다른 점")),
    compareTable(lines, differs),
    same.length ? h("p", { class: "foot" }, "같은 점: ", same.map(([k, v]) => `${k} ${v[0]}`).join(", ")) : null),
    { address: runsHash("compare", rs.map(r => r.id)), again: () => openCompare(picks, missing) });
  read(null);
  if (drawn.length) runDrawerEnd = runChart(host, drawn, read);
}
