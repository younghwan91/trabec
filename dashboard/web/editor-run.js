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

// What follows a refusal: [the next step in words, what the button does]. `again` stands only where asking
// again can succeed. The server's own sentence comes first (editor.js); these never repeat it.
export const ACTS = { again: "확인 요청 다시 받기", close: "창 닫기", enroll: "패스키 등록", jobs: "작업 목록 보기", spend: "지출 보기" };
const REOPEN = ["창을 닫고 미리보기가 끝난 뒤 다시 여세요.", "close"];
const NEXT = {
  passkey: ["패스키를 등록한 뒤 다시 실행하세요.", "enroll"],
  queue: ["작업 목록에서 앞선 작업의 진행을 볼 수 있습니다.", "jobs"],
  budget: ["지출을 확인하고, 비용 상한을 낮추거나 앞선 작업이 끝난 뒤 다시 실행하세요.", "spend"],
  login: ["이 기기의 Tailscale이 켜져 있고 허용된 계정으로 로그인되어 있는지 확인한 뒤 확인 요청을 다시 받으세요.", "again"],
  typed: ["확인 요청을 다시 받아 큰 글자 8개를 새로 적어 주세요.", "again"],
  assertion: ["확인 요청을 다시 받으세요.", "again"],
  max_usd: ["창을 닫고 비용 상한을 고치세요.", "close"],
  max_iter: ["창을 닫고 최대 반복을 고치세요.", "close"],
  "geometry.source": ["", "close"],
};
export function nextStep(res) {
  const field = res.body && res.body.field, own = Object.hasOwn(NEXT, field) ? NEXT[field] : null;
  if (res.offline || !(res.status >= 400 && res.status < 500) || res.status === 429) return { text: "", act: "again" };
  const [text, act] = res.status === 409 && field === "max_usd" ? NEXT.budget  // the budget's refusal, not the form's
    : own || (res.status === 403 && field == null ? NEXT.login : REOPEN);  // guard.py names no field
  return { text, act };
}

// What went wrong at the device (the DOMException of the browser's passkey prompt), in the reader's words:
// {text, raw, act}. act null: the same button asks the passkey again; else what the one button does.
const RETRY_KEY = "[패스키로 실행]을 누르면 다시 묻습니다.";
const DEVICE = {
  NotAllowedError: [`패스키 확인이 취소되었거나 시간이 지났습니다. ${RETRY_KEY}`, null],
  AbortError: [`패스키 확인이 중단되었습니다. ${RETRY_KEY}`, null],
  OperationError: [`다른 패스키 확인이 아직 열려 있습니다. 그 창을 닫은 뒤 ${RETRY_KEY}`, null],
  SecurityError: ["이 주소에서는 등록된 패스키를 쓸 수 없습니다. 창을 닫고 패스키를 등록한 HTTPS 주소로 다시 여세요.", "close"],
  NotSupportedError: ["이 브라우저나 주소에서는 패스키를 쓸 수 없습니다. 창을 닫고 tailnet의 HTTPS 주소로 다시 여세요.", "close"],
};
export function deviceWords(e) {
  const name = e && e.name, raw = String((e && e.message) || e || "");
  const [text, act] = Object.hasOwn(DEVICE, name) ? DEVICE[name] : [`패스키를 쓰지 못했습니다. ${RETRY_KEY}`, null];
  return { text, act, raw: name === "NotAllowedError" ? "" : raw };  // a cancelled prompt is no fault to look up
}

// ---- a job whose outcome is unknown ---------------------------------------------------------------
// Only a 4xx with the server's own reason says that nothing was queued. No answer, a time-out, any 5xx
// and an answer nobody can read leave it open.
export const outcomeUnknown = res => !(res.status >= 400 && res.status < 500 && res.body && typeof res.body.error === "string");
export const LOOK_MS = 4000;  // the list is read at once and again after this long, before it is believed
// The job of the press in the queue's list. `jobs`: the list as just read, null when it could not be.
// `asked`: {draft, rev, digest, run, known}: what was sent, and the ids listed before the press (null: not
// known then). `waited`: ms since the press was found unanswered. {state, job}: "found"; "looking" until the
// second look; then "none", "unknown" (no list), or "maybe" (a job of these conditions, perhaps an older one).
export function jobAfterPress(jobs, asked, waited) {
  const late = waited >= LOOK_MS;
  if (!jobs) return { state: late ? "unknown" : "looking", job: null };
  const same = jobs.filter(j => j.draft === asked.draft && j.rev === asked.rev && j.digest === asked.digest && sameSettings(j.run, asked.run));
  if (asked.known) {
    const job = same.find(j => !asked.known.includes(j.id));
    if (job) return { state: "found", job };
  } else if (same.length) return { state: late ? "maybe" : "looking", job: late ? same[0] : null };
  return { state: late ? "none" : "looking", job: null };
}

// ---- these conditions as a job ------------------------------------------------------------------
// The job that runs, will run or ran exactly revision `rev` of `draft` with these run settings, or
// null: one still going before one that is done; one that was cancelled or failed counts for nothing.
const sameSettings = (a, b) => ["h_mm", "max_iter", "max_usd"].every(k => a && b && a[k] === b[k]);
const SAME = { queued: "대기열에 있습니다", submitting: "준비 중입니다", running: "실행 중입니다", done: "이미 끝까지 실행했습니다" };
export function sameRun(jobs, draft, rev, run) {
  const same = jobs.filter(j => Object.hasOwn(SAME, j.state) && j.draft === draft && j.rev === rev && sameSettings(j.run, run));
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

// Why a job ended, where its own reason says less than the job knows. {limit}: seconds, for a job its time
// limit stopped; the runner gives the exit code None to such a case only, and until 2026-12-25 that was all
// the reason said. {bare: true}: an exit code and no error to read behind it.
export function whyEnded(job) {
  const why = String(job.reason || ""), said = /^제한 시간 (\d+)초/.exec(why), codes = /^케이스별 종료 코드 \[([^\]]*)\]$/.exec(why);
  if (said) return { limit: Number(said[1]) };
  if (!codes) return {};
  return /\bNone\b/.test(codes[1]) && !/[1-9]/.test(codes[1]) && finite(job.timeout_s) ? { limit: job.timeout_s } : { bare: true };
}

// Why the stage of a job is empty: {text, retry}. `retry`: the server may still answer, so it is asked again.
export function stageWords(err) {
  const raw = String((err && err.message) || err || ""), m = /HTTP (\d+)/.exec(raw), status = (err && err.status) || (m ? Number(m[1]) : 0);
  if (status === 404) return { text: "설계 파일이 없습니다. 지워졌거나 옮겨졌을 수 있습니다.", retry: false };
  if (status) return { text: `설계 파일을 불러오지 못했습니다(HTTP ${status}).`, retry: status >= 500 };
  if (err && ["TypeError", "TimeoutError", "AbortError"].includes(err.name)) return { text: "서버가 응답하지 않아 설계 파일을 불러오지 못했습니다.", retry: true };
  return { text: /[.!?]$/.test(raw) ? raw : raw + ".", retry: false };
}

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
