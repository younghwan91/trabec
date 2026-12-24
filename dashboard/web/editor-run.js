// The pure functions of the editor's confirm window and job list (editor.js): how far the window
// was read, the digest in cells, what to do about a refusal, a job's stages, its cost against its
// cap, its reason in plain words, and the small convergence curve. They only word and measure what
// the server sent: no check of the run path lives here (those are editor-form.js's and the
// server's). No DOM; tests/dashboard/test_editor_run_js.py runs this file under node.

const finite = v => typeof v === "number" && Number.isFinite(v);

// ---- the confirm window ------------------------------------------------------------------------
// The share of the window seen so far, 0-100 whole percent. 100 only when `done` (the lock's own
// answer, confirmUnlocked): the meter never says "read" before the typing box opens.
export function readPercent(seenPx, scrollHeight, done) {
  if (done) return 100;
  if (!(finite(seenPx) && finite(scrollHeight) && scrollHeight > 0)) return 0;
  return Math.max(0, Math.min(99, Math.floor(seenPx / scrollHeight * 100)));
}

// {prefix, digits, rest} of "sha256:<64 hex>": the 8 digits to type apart from the rest; the three
// joined are the digest as sent. A digest of another shape stays whole, in `rest`.
export function digestParts(digest) {
  const m = /^(sha256:)([0-9a-f]{8})([0-9a-f]*)$/.exec(String(digest));
  return m ? { prefix: m[1], digits: m[2], rest: m[3] } : { prefix: "", digits: "", rest: String(digest) };
}

// The first digit typed wrong, counted from 1; null while everything typed so far is right.
export function firstWrong(typed, digits) {
  const t = String(typed).toLowerCase();
  for (let i = 0; i < t.length; i++) if (t[i] !== digits[i]) return i + 1;
  return null;
}

// What the reader can do about a refusal that names `field`, after the server's own words.
const REOPEN = "창을 닫고 미리보기가 끝난 뒤 다시 여세요.";
const ADVICE = {
  max_usd: "창을 닫고 비용 상한을 낮추거나, 앞선 작업이 끝난 뒤 다시 시도하세요.",
  max_iter: "창을 닫고 최대 반복을 고치세요.",
  h_mm: REOPEN, digest: REOPEN, rev: REOPEN, draft: REOPEN, run: REOPEN,
  typed: "확인 요청을 다시 받아 큰 글자 8개를 새로 적어 주세요.",
  assertion: "확인 요청을 다시 받으세요.",
};
export const adviceFor = field => Object.hasOwn(ADVICE, field) ? ADVICE[field] : "";
// Whether that is to close the window: the button under the refusal then does it.
export const adviceCloses = field => adviceFor(field).startsWith("창을 닫고");

// ---- these conditions as a job ------------------------------------------------------------------
// The job that runs, will run or ran exactly revision `rev` of `draft` with these run settings, or
// null: one still going before one that is done; one that was cancelled or failed counts for nothing.
const SAME = { queued: "대기열에 있습니다", submitting: "준비 중입니다", running: "실행 중입니다", done: "이미 끝까지 실행했습니다" };
export function sameRun(jobs, draft, rev, run) {
  const same = jobs.filter(j => Object.hasOwn(SAME, j.state) && j.draft === draft && j.rev === rev
    && ["h_mm", "max_iter", "max_usd"].every(k => j.run && j.run[k] === run[k]));
  return same.find(j => j.state !== "done") || same[0] || null;
}
// "#14로" but "#13으로": the particle follows the number as it is read (영/십, 삼, 육 end in a consonant).
export const sameRunText = job => `이 조건은 작업 #${Number(job.id)}${/[036]$/.test(job.id) ? "으로" : "로"} ${SAME[job.state]}.`;

// ---- the job list ------------------------------------------------------------------------------
export const STAGES = ["대기", "준비", "실행", "끝"];

// A job that waits or is under way: its row stands above the ended ones and shows its stages.
const GOING = ["queued", "submitting", "running"];
export const jobGoing = job => GOING.includes(job.state);
// The list's order: what waits or runs first, each part as the server sent it (newest first).
export const jobOrder = jobs => [...jobs.filter(jobGoing), ...jobs.filter(j => !jobGoing(j))];
// The four stages of such a job, each "done" | "now" | "next"; null once it ended: its mark says how.
export function jobStages(job) {
  const at = GOING.indexOf(job.state);
  return at < 0 ? null : STAGES.map((_, i) => i < at ? "done" : i === at ? "now" : "next");
}

// The class of a job's mark, in the list and over its 3D view alike (app.css has one form per state): a done
// job wears its label's (.ver), any other its state's. Green is the label's alone, and whatever says
// "결과 아님" is solid or tinted, never the neutral border.
const TONE = { running: "solid warn", refused: "bad", failed: "bad", aborted: "bad", stopped: "warn", budget_refused: "warn" };
export const jobLabel = job => /^[a-z_]+$/.test(job.label || "") && job.label !== "running" ? job.label : "unknown";
export const jobMark = job => job.state === "done" ? `ver ${jobLabel(job)}` : `st-mark ${TONE[job.state] || ""}`.trim();

// Seconds from the request to the last record of an ended job; null when a time is missing.
export function jobSeconds(job) {
  const a = Date.parse(job.created_at), b = Date.parse(job.updated_at);
  return Number.isFinite(a) && Number.isFinite(b) && b >= a ? (b - a) / 1000 : null;
}

// {percent, over}: what an ended job spent of its cap; null without a cap or an amount.
export function jobSpent(job) {
  const cap = job.run && job.run.max_usd;
  if (!(finite(cap) && cap > 0 && finite(job.usd))) return null;
  return { percent: Math.round(job.usd / cap * 100), over: job.usd > cap };
}

// The parts of jobStatus grouped by the place they take in a row, [[slot, [text, ...]], ...]: the
// first is the state, an amount is money, the rest are facts (neighbours of one kind share a slot).
// Joined by " · " they are the row's one line of text, in jobStatus's order.
export function statusSlots(parts) {
  const out = [];
  parts.forEach((text, i) => {
    const slot = i === 0 ? "state" : / USD/.test(text) ? "cost" : "facts", last = out[out.length - 1];
    if (last && last[0] === slot) last[1].push(text); else out.push([slot, [text]]);
  });
  return out;
}

// ---- the convergence curve -----------------------------------------------------------------------
// GET /api/live/steps as {d, first, last, lo, hi, now, x, y} in a w x h box, or null with fewer than
// two readable steps. J/J0 grows upwards; (x, y) is the last point. Where the live file does not hold J0
// the values are of the first step, and `name` says which of the two they are.
export function curveShape(curve, w, h, pad = 3) {
  const pts = ((curve && curve.steps) || []).filter(p => Array.isArray(p) && finite(p[0]) && finite(p[1]));
  if (pts.length < 2) return null;
  const known = finite(curve.j0) && curve.j0 > 0, base = known ? curve.j0 : pts[0][1];
  if (!base) return null;
  const name = known ? "J/J0" : pts[0][0] > 0 ? `J, 반복 ${pts[0][0]}회 = 1` : "J, 첫 반복 = 1";
  const v = pts.map(p => p[1] / base), lo = Math.min(...v), hi = Math.max(...v);
  const first = pts[0][0], last = pts[pts.length - 1][0];
  const x = s => last === first ? 0 : (s - first) / (last - first) * w;
  const y = j => hi === lo ? h / 2 : pad + (hi - j) / (hi - lo) * (h - 2 * pad);
  const now = v[v.length - 1];
  return { d: pts.map((p, i) => (i ? "L" : "M") + x(p[0]).toFixed(1) + " " + y(v[i]).toFixed(1)).join(""),
    name, first, last, lo, hi, now, x: x(last), y: y(now), points: pts.length };
}
