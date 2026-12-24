// trabec research dashboard: Modal 지출.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- Modal 지출: one headline, spend.py's `floor` (the rule the editor's budget checks) -----------
// floor = the larger of (ledger header + editor spend lines the ledger does not list yet) and the
// run records; `led` is the header's own figure, `unrec` the editor spend added to it. Without a ledger to read
// it is everything the page lists, once each, and only the least that was spent (`least`).
function spendTotal(s = D.spend) {
  if (spendLost(s)) {
    const all = spendListed(s), sum = all.reduce((a, e) => a + e.usd, 0), known = s.floor && isNum(s.floor.usd) ? s.floor.usd : 0;
    return { used: all.length || known ? Math.max(sum, known) : null, cap: s.total ? s.total.cap_usd : null, rec: s.total ? s.total.spent_usd : null, led: null, unrec: 0,
             from: all.length || known ? "목록" : null, estimate: all.some(e => e.estimate), least: true };
  }
  const f = s.floor || {}, rec = s.total ? s.total.spent_usd : null, led = s.ledger ? s.ledger.usd : null;
  const used = isNum(f.usd) ? f.usd : null, useLedger = used != null && f.from === "ledger";
  const unrec = (f.unrecorded || []).reduce((a, u) => a + (isNum(u.usd) ? u.usd : 0), 0);
  return { used, cap: s.total ? s.total.cap_usd : null, rec, led, unrec, from: used == null ? null : useLedger ? "원장" : "지출 기록",
           estimate: used != null && (useLedger ? s.ledger.estimate === true || unrec > 0 : !!(s.total && s.total.estimate)),
           least: used != null && !useLedger && spendUnread(s) > 0 };
}
const spendLost = s => !!s.ledger && !isNum(s.ledger.usd);
// A ledger that was never written is no loss: "not yet" (rule of the page: red is for what is there or was).
const spendNoLedger = s => !!(s.ledger && s.ledger.missing);
const spendUnread = s => (s.errors || []).length + (s.unlisted_errors || []).length;
// Without any amount: whether that means nothing was spent yet, or that what was spent cannot be known.
const spendUnknown = s => spendTotal(s).used == null && ((!!s.ledger && !!s.ledger.error && !spendNoLedger(s)) || spendUnread(s) > 0 || (s.unpriced || []).length > 0);
// Why the ledger gives no total, in the reader's words; the server's own text is the tooltip.
function spendLedgerWhy(s) {
  const e = String((s.ledger && s.ledger.error) || "");
  if (/^ledger gone/.test(e) || /^no ledger file/.test(e)) return "있던 원장 파일이 없어져 지출 합계를 알 수 없습니다.";
  return /^no 'Modal spend so far'/.test(e) ? "원장에 합계를 적은 줄(Modal spend so far)이 없어 지출 합계를 알 수 없습니다." : "원장 파일을 읽지 못해 지출 합계를 알 수 없습니다.";
}
// Every batch the page knows a cost of, once: the spend lines, the batches without one, and the editor's runs
// that only its own log still knows.
function spendListed(s) {
  const rows = [...(s.entries || []), ...(s.unlisted || [])], has = new Set(rows.map(e => e.out_dir));
  const gone = ((s.floor && s.floor.unrecorded) || []).filter(u => u.logged && !has.has(u.out_dir)).map(u => ({ ...u, phase: "editor", estimate: true }));
  return [...rows, ...gone].filter(e => isNum(e.usd));
}
// A phase that only a catch-all rule gives is a guess: such a run has none.
const spendPhaseOf = e => e.phase_assumed ? null : e.phase ?? null;
// As of when the ledger's total holds: its own words, else the time of its file, called that.
function spendAsOf(s = D.spend) {
  const led = s.ledger || {}, own = spendDate(led.as_of), file = spendDate(led.file_mtime);
  if (!isNum(led.usd)) return null;
  return own ? `${spendWhen(own)} 기준` : file ? `원장 파일 시각 ${spendWhen(file)} 기준` : null;
}
const ledgerNotes = s => ((s.ledger && s.ledger.warnings) || []).map(w => "원장 머리말 일부를 읽지 못했습니다: " + w);
const PHASE_KO = { reserve: "예비", editor: "편집기" };
// Per phase, the larger of its run records and the ledger header's figure for it (the records of
// removed worktrees are gone, so they can fall short), with the source it came from. Without a ledger to read,
// what the page lists for it: null without a run of that phase, since those without a phase may be its own; 0 when
// nothing was lost and every run has its phase.
function phaseRows(s = D.spend) {
  if (spendLost(s)) {
    const all = spendListed(s), keys = [...new Set([...(s.phases || []).map(p => p.phase), ...all.map(spendPhaseOf).filter(Boolean)])];
    const zero = spendNoLedger(s) && !spendUnread(s) && all.every(e => spendPhaseOf(e) != null) ? 0 : null;
    return keys.map(key => {
      const mine = all.filter(e => spendPhaseOf(e) === key), p = (s.phases || []).find(x => x.phase === key) || {};
      return { key, phase: PHASE_KO[key] || key, used: mine.length ? mine.reduce((a, e) => a + e.usd, 0) : zero, cap: isNum(p.cap_usd) ? p.cap_usd : null, ledgerCap: null,
               estimate: mine.some(e => e.estimate), from: mine.length ? "목록" : null, least: true };
    });
  }
  return (s.phases || []).map(p => {
    const rec = isNum(p.spent_usd) ? p.spent_usd : null, led = isNum(p.ledger_usd) ? p.ledger_usd : null;
    const useLedger = led != null && (rec == null || led >= rec);
    const used = useLedger ? led : rec;
    const from = useLedger ? "원장" : rec != null && p.runs > 0 ? "지출 기록" : null;
    return { key: p.phase, phase: PHASE_KO[p.phase] || p.phase, used, cap: isNum(p.cap_usd) ? p.cap_usd : p.ledger_cap_usd ?? null,
             ledgerCap: p.ledger_cap_usd ?? null, estimate: useLedger ? !!s.ledger && s.ledger.estimate === true : !!p.estimate, from };
  });
}

// ---- what the view says and draws (pure; tests/dashboard/test_spend_js.py) ------------------------
const SPEND_WARN = 80;  // % of a cap from which the page says so
const spendLevel = r => r == null ? null : r > 100 ? "bad" : r >= SPEND_WARN ? "warn" : null;
const spendSum = v => fmtMoney(v, { total: true });
// What a cap that is nearly or fully used says under its bar (`key`: its phase, "" the total): only what its row or the
// headline does not. By how much a cap is passed stands there; a phase's cap comes from the dashboard's configuration,
// and when the ledger names another one the sentence says so, for the reader to settle.
function spendAlerts(total, rows) {
  const out = [];
  for (const p of [total, ...rows]) {
    const r = ratio(p.used, p.cap), level = spendLevel(r);
    if (!level) continue;
    const text = [r < 100 ? `${p.least ? "적어도 " : ""}상한의 ${Math.floor(r)}%를 썼습니다.` : p.used - p.cap < 0.005 ? "상한에 닿았습니다." : null,
      p.least && p.key && r < 100 ? `상한까지 많아야 ${spendSum(p.cap - p.used)} USD 남았습니다.` : null,  // its row has no figure for it
      isNum(p.ledgerCap) && Math.abs(p.ledgerCap - p.cap) >= 0.005 ? `원장에는 상한이 ${spendSum(p.ledgerCap)} USD로 적혀 있습니다.` : null].filter(Boolean).join(" ");
    if (text) out.push({ key: p.key ?? "", level, text });
  }
  return out;
}
// What can still be spent, said once under the phases when their rooms promise more than the total leaves:
// a phase's figure is the room under its own cap, not money that is there. null when they do not, or when no ledger
// says what the phases used.
function spendRoom(total, rows) {
  if (!isNum(total.used) || !isNum(total.cap) || total.least) return null;
  const left = Math.max(0, total.cap - total.used), room = rows.reduce((a, p) => a + (isNum(p.used) && isNum(p.cap) ? Math.max(0, p.cap - p.used) : 0), 0);
  if (room <= left + 0.005) return null;
  return left < 0.005 ? "단계 상한은 남아 있어도 전체 상한을 다 써서 더 쓸 수 없습니다."
    : "[상한까지]가 더 많아도 모든 단계를 합해 [남은 돈]까지만 쓸 수 있습니다.";
}
// A round step that cuts `max` into at most `n` parts.
function spendStep(max, n) {
  const raw = Math.max(max, 1e-6) / n, ten = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 5, 10].map(m => m * ten).find(v => v >= raw * (1 - 1e-9)) || 10 * ten;
}
// The runner's "20261220T150126Z", an ISO time or a bare day (KST) -> {t, day}; null when it is neither.
function spendDate(v) {
  const s = String(v ?? "").trim(), c = /^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z$/.exec(s), day = /^\d{4}-\d\d-\d\d$/.test(s);
  if (!c && !/^\d{4}-\d\d-\d\d/.test(s)) return null;
  const t = Date.parse(c ? `${c[1]}-${c[2]}-${c[3]}T${c[4]}:${c[5]}:${c[6]}Z` : day ? s + "T00:00:00+09:00" : s);
  return Number.isNaN(t) ? null : { t, day };
}
// The dated runs in order with their sum so far. What has no date has no place on a time axis: `bare` are the runs
// without one, `rest` is what `used` holds beyond the runs.
function spendTimeline(entries, used) {
  const dated = entries.map(e => ({ e, at: spendDate(e.date) })).filter(x => x.at && isNum(x.e.usd)).sort((a, b) => a.at.t - b.at.t);
  const sum = dated.reduce((a, x) => a + x.e.usd, 0), none = entries.filter(e => !spendDate(e.date) && e.usd > 0);
  const bare = { n: none.length, usd: none.reduce((a, e) => a + e.usd, 0), estimate: none.some(e => e.estimate) };
  const rest = isNum(used) ? used - sum - bare.usd : 0;
  let acc = 0;
  return { sum, bare, rest: rest >= 0.005 ? rest : 0, estimate: dated.some(x => x.e.estimate),
           points: dated.map(x => ({ e: x.e, t: x.at.t, day: x.at.day, total: acc += x.e.usd })) };
}
// The amounts that stand beside the line, each with what it is: [{name, usd, estimate, text}]. Where the ledger is written
// further than the last listed run, its rest says that later money is in there; both times stand in the view already.
function spendRest(s, line, phase, estimate) {
  const out = [], own = spendDate(s.ledger && s.ledger.as_of), last = line.points[line.points.length - 1], word = spendPhase(phase || null);
  const guessed = [...(s.entries || []), ...(s.unlisted || [])].some(e => spendPhaseOf(e) == null);
  if (line.rest) out.push(phase
    ? { name: `목록에 없는 ${word} 지출`, usd: line.rest, estimate, text: `원장의 ${word} 합계에서 이 단계의 실행을 뺀 금액입니다.${guessed ? " 단계가 적히지 않은 실행은 [미지정]에 있습니다." : ""}` }
    : { name: "날짜를 모르는 지출", usd: line.rest, estimate, text: "원장 합계에서 목록의 실행을 뺀 금액입니다."
      + (own && last && own.t > last.t ? " 마지막 실행 뒤에 쓴 돈도 들어 있습니다." : "") });
  if (line.bare.n) out.push({ name: `날짜가 적히지 않은 실행 ${line.bare.n}건`, usd: line.bare.usd, estimate: line.bare.estimate, text: null });
  return out;
}
// Runs no rule gives a phase are a row of their own, so the rows add up to the records.
const SPEND_NONE = "?";
function spendParts(s) {
  const lost = spendLost(s), none = lost ? spendListed(s).filter(e => spendPhaseOf(e) == null) : [], rows = phaseRows(s);
  const un = lost ? { spent_usd: none.reduce((a, e) => a + e.usd, 0), estimate: none.some(e => e.estimate) } : s.unassigned || {};
  return un.spent_usd > 0 ? [...rows, { key: SPEND_NONE, phase: "미지정", used: un.spent_usd, cap: null, estimate: !!un.estimate, from: lost ? "목록" : "지출 기록" }] : rows;
}
const spendIn = phase => e => !phase || (phase === SPEND_NONE ? null : phase) === spendPhaseOf(e);
const spendRun = e => String(e.out_dir || "—").replace(/-\d{8}T\d{6}Z$/, "");
const spendDevice = e => e.gpu === "none" ? `CPU ${e.cpu ?? ""}`.trim() : e.gpu || "—";
const spendPhase = k => k == null ? "미지정" : PHASE_KO[k] || k;
const SPEND_SORT = { run: e => [e.title, spendRun(e)].filter(Boolean).join(" "), date: e => (spendDate(e.date) || { t: -Infinity }).t, device: spendDevice, usd: e => e.usd, phase: e => spendPhase(spendPhaseOf(e)) };
// Every run with a cost, once: the spend lines, then the batches only their own summary names (spend.py
// keeps an out_dir in one of the two). With /api/runs each gets its `title` and its `runs`, one per case.
function spendRows(s, runs) {
  const by = new Map();
  for (const r of runs) if (r.source === "modal") by.set(r.out_dir, [...(by.get(r.out_dir) || []), r]);
  return [...(s.entries || []), ...(s.unlisted || []).map(e => ({ ...e, unlisted: true }))].map(e => {
    const mine = by.get(e.out_dir) || [], titles = [...new Set(mine.map(runTitle))];
    return { ...e, runs: mine, title: !titles.length ? null : titles.length === 1 ? titles[0] : `${titles[0]} 외 ${titles.length - 1}가지` };
  });
}
const spendCost = rows => rows.reduce((a, e) => a + e.usd, 0);
// Where the list's sum comes from when no spend line holds a part of it: the sum's tooltip, for it changes no figure.
function spendFrom(rows) {
  const un = rows.filter(e => e.unlisted);
  return un.length ? `${un.length === rows.length ? "모두" : `이 가운데 ${un.length}건 ${spendSum(spendCost(un))} USD는`} 지출 기록에 없어 실행이 남긴 비용으로 셌습니다.` : null;
}
// A list whose sum is above the money spent (`used`) says so: runs are missing there. Else null.
const spendGap = (rows, used, phase = "전체") => isNum(used) && spendCost(rows) > used + 0.005
  ? `합이 ${phase} 지출 ${spendSum(used)} USD보다 큽니다. 원장이나 지출 기록에 빠진 실행이 있습니다.` : null;
function spendFind(entries, { phase = "", q = "", by = "date", dir = -1 } = {}) {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean), key = SPEND_SORT[by] || SPEND_SORT.date;
  const mine = spendIn(phase), text = e => [e.title, e.out_dir, spendDevice(e), spendPhase(spendPhaseOf(e)), e.root].join(" ").toLowerCase();
  const cmp = (a, b) => { const x = key(a), y = key(b); return x === y ? 0 : typeof x === "string" ? x.localeCompare(y, "ko", { numeric: true }) : x < y ? -1 : 1; };
  return entries.filter(e => mine(e) && words.every(w => text(e).includes(w))).sort((a, b) => dir * cmp(a, b));
}

// ---- drawing ---------------------------------------------------------------------------------------
const SPEND_PAGE = 30, SPEND_COLS = { run: "실행", date: "시작", device: "장치", phase: "단계", usd: "비용, USD" };
const SPEND = { key: null, phase: "", q: "", all: false, rows: [], sort: pref("spend.sort", { by: "date", dir: -1 }), opts: null, at: null, line: null, ui: null, find: false, charted: new Set() };
const SPEND_FEW = 8;  // up to so many runs the list is read, not searched
const SPEND_DAY = new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", month: "long", day: "numeric" });
const spendWhen = d => !d ? "날짜 없음" : (d.day ? SPEND_DAY : KST).format(new Date(d.t));

function renderSpend() {
  // the 30 s refresh redraws nothing unless the answer changed: the focus and the readout stay
  const runs = (D.runs && Array.isArray(D.runs.runs) && D.runs.runs) || [];
  const key = JSON.stringify([D.spend || null, quietKey("spend"), quietKey("runs")]) + runSig(runs);  // runs.js: a row says how its runs stand, and opens them
  if (key === SPEND.key) return;
  const ok = !!(D.spend && D.spend.total), s = D.spend;
  SPEND.rows = ok ? spendRows(s, runs) : [];
  $("spend-detail").hidden = !ok || (spendTotal(s).used == null && !SPEND.rows.length);  // nothing spent: said once
  if (!ok) fill($("spend"), quiet("spend"));
  else {
    fill($("spend"), spendNotes(s), spendHead(s), spendPhases(s));
    const reading = SPEND.at != null && SPEND.line ? SPEND.line.points[SPEND.at].e.out_dir : null;
    spendControls(s);
    drawSpendDetail();
    const at = reading == null ? -1 : SPEND.line.points.findIndex(p => p.e.out_dir === reading);
    if (at >= 0 && SPEND.x) spendRead(at);  // new runs came: the reader stays at the one that is read
  }
  SPEND.key = key;
}
// What makes the numbers below incomplete, said before them.
function spendNotes(s) {
  const note = (text, tip) => quietNote(text, { lost: true, title: tip || null });
  return [
    s.ledger && s.ledger.error && !spendNoLedger(s) ? note(spendLedgerWhy(s) + (spendTotal(s).from ? " 아래 목록에 있는 실행만 셌습니다." : ""), s.ledger.error) : null,
    s.floor && s.floor.error ? note("편집기 지출이 원장에 이미 있는지 확인하지 못했습니다.", s.floor.error) : null,
    ledgerNotes(s).map(n => note(n)),
    leftOut("spend", { says: spendTotal(s).from === "원장" ? "해 아래 목록에서 뺐습니다." : "해 합계와 목록에서 뺐습니다." })];
}
function spendHead(s) {
  const t = spendTotal(s), left = isNum(t.used) && isNum(t.cap) ? t.cap - t.used : null;
  const [label, value] = left == null ? ["쓴 돈", t.used] : left < 0 ? ["상한을 넘은 돈", -left] : ["남은 돈", left];
  const bound = !t.least ? null : left != null && left >= 0 ? "많아야 " : "적어도 ";
  if (t.used == null) return spendUnknown(s) ? emptyState("쓴 돈을 알 수 없습니다", (s.unpriced || []).length ? `비용이 적히지 않은 실행이 ${s.unpriced.length}건 있습니다.` : spendUnread(s) ? "있는 지출 기록을 읽지 못했습니다." : "합계를 대신할 실행별 기록도 없습니다.")
    : emptyState("아직 지출 기록이 없습니다", ["Modal 실행이 끝나면 쓴 돈과 남은 돈이 여기에 나옵니다.", isNum(t.cap) ? `상한은 ${spendSum(t.cap)} USD입니다.` : null,
      spendNoLedger(s) ? "합계를 적는 원장도 아직 없습니다. 에이전트가 만듭니다." : null].filter(Boolean).join(" "));
  const src = [t.least ? (spendNoLedger(s) ? "원장이 아직 없어 아래 목록의 실행만 셌습니다. 원장은 에이전트가 만듭니다. " : "") + "목록에 없는 지출이 있으면 남은 돈은 이보다 적습니다." : (t.from === "원장" && spendAsOf(s)) || `${t.from} 기준`,
    t.from === "원장" && t.unrec >= 0.005 ? `원장에 아직 없는 편집기 지출 ${fmtMoney(t.unrec)} USD도 ${left != null && left >= 0 ? "뺀" : "더한"} 금액` : null].filter(Boolean).join(" · ");
  return h("div", { class: "spend-head" }, h("h2", { class: "label" }, label),
    h("p", { class: "spend-left" + (left != null && left < 0 ? " over" : "") }, bound, h("b", { class: "headline big" }, spendSum(value)), " USD", est(t.estimate)),
    h("p", { class: "spend-src", title: t.from === "원장" && s.ledger.source ? s.ledger.source : null }, src));
}
// The total and every phase on one USD scale: a track as long as the cap, the spend in it, what is
// over the cap past the cap line. A cell is worth the same money in every row. A cap that needs a
// look says so right under its own bar.
function spendPhases(s) {
  const t = spendTotal(s), rows = [{ ...t, key: "", phase: "전체", all: true }, ...spendParts(s)], room = spendRoom(t, phaseRows(s));
  const top = Math.max(0, ...rows.flatMap(p => [p.used, p.cap]).filter(isNum));
  if (!top || t.used == null) return null;  // caps alone are no spending: the sentence above names the total's
  // all of it estimated: the head says so once, and the rows do not
  const guess = rows.every(p => p.estimate || !p.used), alerts = spendAlerts(t, phaseRows(s));
  const step = spendStep(top, 60), n = Math.ceil(top / step - 1e-9), pct = v => v / (n * step) * 100 + "%";
  const part = (cls, from, to) => { const i = h("i", { class: cls }); i.style.left = pct(from); i.style.width = pct(to - from); return i; };
  const cell = (cls, ...kids) => h("span", { role: "cell", class: cls }, kids);
  const row = p => {
    const used = p.used || 0, cap = isNum(p.cap) ? p.cap : null, over = cap != null && used > cap, level = spendLevel(ratio(p.used, p.cap));
    const cells = h("span", { class: "cells" }, cap ? part("cap", 0, cap) : null,
      used ? part("used" + (level === "warn" ? " warn" : ""), 0, over ? cap : used) : null, over ? part("used bad", cap, used) : null);
    cells.style.setProperty("--n", n);
    const line = cap != null ? h("i", { class: "cap-line" }) : null, say = alerts.find(a => a.key === p.key);
    if (line) line.style.left = pct(cap);
    const left = cap == null || !isNum(p.used) || (p.least && !over) ? "—" : over ? `${spendSum(used - cap)} 초과` : spendSum(cap - used);
    return h("div", { role: "row", class: "spend-phase" + (p.all ? " all" : "") },
      h("span", { role: "rowheader", class: "name" }, h("b", null, p.phase), " ", p.from && p.from !== t.from ? h("small", null, p.from) : null),
      h("span", { class: "plot", "aria-hidden": "true" }, cells, line),
      cell("num v", h("small", null, guess ? "추정 사용 " : "사용 "), spendSum(p.used), est(!guess && p.estimate && p.used > 0)),
      cell("num v", h("small", null, "상한 "), spendSum(p.cap)),
      p.all ? null : cell("num v" + (over ? " over" : ""), over ? glyph("alert") : h("small", null, "상한까지 "), left),  // the total's is the headline
      say ? cell("say " + say.level, over ? null : glyph("alert"), h("span", null, say.text)) : null);
  };
  return h("div", { class: "card" }, h("div", { class: "spend-phases", role: "table", "aria-label": "단계별 지출과 상한 (USD)" },
    h("div", { role: "row", class: "spend-phase head" }, cell("name"), h("span", { class: "spend-key", "aria-hidden": "true" }, `한 칸 ${fmtUsd(step, step < 0.1 ? 3 : 2)} USD, 세로선은 상한`),
      [guess ? "추정 사용" : "사용", "상한", "상한까지"].map(x => h("span", { role: "columnheader", class: "num v" }, x))),
    rows.map(row)), room ? h("p", { class: "spend-room" }, room) : null);
}

// The search, the phase choice and the column heads are built once; only what they rule is redrawn.
// They stand over one panel: the spend over time and the runs it is made of.
function spendControls(s) {
  if (!SPEND.ui) {
    const search = searchBox("실행, 장치로 찾기", "", q => { SPEND.q = q; SPEND.all = false; drawSpendDetail(); spendSay(); }, () => [...SPEND.ui.table.querySelectorAll("tbody .c-run button")].filter(runsShown));
    const head = h("tr", { role: "row" }, Object.entries(SPEND_COLS).map(([k, name]) =>
      h("th", { role: "columnheader", scope: "col", class: "c-" + k, "data-by": k }, h("button", { type: "button", onclick: () => spendSortBy(k) }, name))),
      h("th", { role: "columnheader", class: "c-go" }, h("span", { class: "sr" }, "열기")));
    const sum = h("p", { class: "spend-sum num" }), gaps = h("div", { class: "spend-gaps" }), rows = h("tbody", { role: "rowgroup" }), none = h("div"), pick = h("div", { class: "spend-pick" });
    const table = h("table", { class: "tbl bleed spend-table", role: "table", "aria-label": "실행별 지출" }, h("thead", { role: "rowgroup" }, head), rows);
    const plot = h("div", { class: "spend-plot", tabindex: "0", role: "slider", "aria-valuemin": 0 }), legend = h("div", { class: "spend-legend" }), read = h("p", { class: "spend-read num" }), aside = h("div", { class: "spend-rest" });
    const chart = h("div", { class: "spend-line" }, legend, plot, read), time = h("div", { class: "spend-time" }, chart, aside);
    const tools = h("div", { class: "toolbar" }, search, pick);
    runsArrows(table, () => runsShown(search.querySelector("input")));  // runs.js
    SPEND.ui = { search, tools, head, sum, gaps, rows, none, table, plot, legend, read, aside, time, chart, pick };
    fill($("spend-detail"), h("div", { class: "spend-title" }, secTitle("실행별 지출"), sum), gaps, tools, h("div", { class: "card" }, time, table, none));
    const newest = () => { if (SPEND.line && SPEND.line.points.length && SPEND.x) spendRead(null); };
    readCurve(plot, px => spendPoint(px - plot.getBoundingClientRect().left), newest);  // runs.js
    plot.addEventListener("blur", newest);
    plot.addEventListener("keydown", e => {
      const n = SPEND.line ? SPEND.line.points.length : 0, i = SPEND.at ?? n - 1;
      const to = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: n - 1 }[e.key];
      if (to == null || !n) return;
      e.preventDefault();
      spendRead(Math.max(0, Math.min(n - 1, to)));
    });
    new ResizeObserver(() => { if (plot.clientWidth && plot.clientWidth !== SPEND.width) drawSpendTime(); }).observe(plot);
  }
  const { pick } = SPEND.ui, opts = [["", "전체"], ...spendParts(s).filter(p => p.used > 0 || SPEND.rows.some(spendIn(p.key))).map(p => [p.key, p.phase])];
  if (SPEND.rows.some(spendIn(SPEND_NONE)) && !opts.some(o => o[0] === SPEND_NONE)) opts.push([SPEND_NONE, "미지정"]);
  // once shown, the tools stay for the life of the page
  SPEND.find = SPEND.find || SPEND.rows.length > SPEND_FEW || !!SPEND.q || !!SPEND.phase;
  SPEND.ui.tools.hidden = !SPEND.find;
  if (JSON.stringify(opts) !== SPEND.opts) {
    SPEND.opts = JSON.stringify(opts);
    if (!opts.some(o => o[0] === SPEND.phase)) SPEND.phase = "";
    pick.hidden = opts.length < 3;
    fill(pick, segmented("단계", opts, SPEND.phase, v => { SPEND.phase = v; SPEND.all = false; drawSpendDetail(); spendSay(); }));
  }
}
function spendSortBy(by) {
  const now = SPEND.sort;
  SPEND.sort = { by, dir: now.by === by ? -now.dir : by === "usd" || by === "date" ? -1 : 1 };
  setPref("spend.sort", SPEND.sort);
  drawSpendRows();
}
const spendList = () => spendFind(SPEND.rows, { phase: SPEND.phase, q: SPEND.q, ...SPEND.sort });
// What is left and what it cost, for whoever does not see the list change.
function spendSay() {
  const list = spendList();
  said(list.length ? `${list.length}건, ${spendSum(list.reduce((a, e) => a + e.usd, 0))} USD` : "찾는 실행이 없습니다");
}
function drawSpendDetail() { SPEND.at = null; drawSpendTime(); drawSpendRows(); }
// The money of the chosen phase, or of all.
const spendPart = () => (SPEND.phase ? spendParts(D.spend).find(r => r.key === SPEND.phase) : { ...spendTotal(), phase: "전체" }) || { used: null, cap: null, phase: "미지정" };

// One case opens its run; a batch of several lists its cases in 실행.
// What a row is called: its run, or the batch and how many of its runs FEM confirmed.
const spendHeard = (e, always = false) => [e.runs.length === 1 ? runHeard(e.runs[0], always) : e.runs.length ? `${e.title} ${spendRun(e)}, 실행 ${e.runs.length}건, 그중 FEM 확인 ${e.runs.filter(r => runVerdict(r) === "result").length}건` : spendRun(e),
  e.complete === false ? "미완료" : null].filter(Boolean).join(", ");
const spendOpen = e => e.runs.length > 1 ? runsFind(e.out_dir) : openRun(e.runs[0]);
// All that a row shows or opens (keptRows, runs.js).
const spendSig = ({ runs, ...e }, max, mixed) => JSON.stringify([e, max, mixed]) + runs.map(r => runSig(r) + runVolumeTold(r)).join("\n");
function spendRow(e, max, mixed) {
  const n = e.runs.length, bare = !n, date = spendDate(e.date);
  const name = n === 1 ? runLabel(e.runs[0]) : h("span", { class: "run-id", title: `${e.title || ""}\n${e.out_dir}`.trim() }, h("b", null, bare ? spendRun(e) : e.title),
    bare ? null : h("span", { class: "dir" }, spendRun(e)), n > 1 ? [" ", h("span", { class: "dir num" }, `· 실행 ${n}건`)] : null);
  const cell = (cls, ...kids) => h("td", { role: "cell", class: cls }, kids);
  return h("tr", { role: "row", class: bare ? null : "opens", onclick: bare ? null : ev => { if (!ev.target.closest("button")) spendOpen(e); } },
    h("th", { class: "c-run", role: "rowheader", scope: "row", "aria-label": spendHeard(e) }, bare ? name : h("button", { type: "button", "data-f": "spend|" + e.out_dir, "aria-label": spendHeard(e, true), onclick: () => spendOpen(e) }, name), e.complete === false ? mark("미완료", "warn", { small: true }) : null),
    cell("c-date num", !date || date.day ? spendWhen(date) : when(new Date(date.t).toISOString())),
    cell("c-device", h("span", { title: spendDevice(e) }, spendDevice(e))),
    cell("c-phase", spendPhase(spendPhaseOf(e))),
    cell("c-usd num", h("span", null, bar(ratio(e.usd, max), null, true), mixed ? est(e.estimate) : null, h("b", { title: `${e.usd} USD` }, fmtMoney(e.usd)))),
    cell("c-go", bare ? null : chevron()));
}
function drawSpendRows() {
  const { head, sum, gaps, rows, none, table, search } = SPEND.ui, all = SPEND.rows;
  const list = spendList(), max = Math.max(0, ...all.map(e => e.usd));
  const total = rs => rs.reduce((a, e) => a + e.usd, 0), guess = list.length > 0 && list.every(e => e.estimate), mixed = !guess && list.some(e => e.estimate);
  for (const th of head.children) {
    const on = all.length > 1 && th.dataset.by === SPEND.sort.by;  // one run has no order
    on ? th.setAttribute("aria-sort", SPEND.sort.dir < 0 ? "descending" : "ascending") : th.removeAttribute("aria-sort");
    const b = th.querySelector("button");
    if (b) b.disabled = all.length < 2;
    if (b) fill(b, th.dataset.by === "usd" && guess ? "추정 비용, USD" : SPEND_COLS[th.dataset.by], on ? glyph(SPEND.sort.dir < 0 ? "down" : "up", true) : null);
  }
  fill(sum, `${list.length}건 `, h("b", null, spendSum(total(list))), " USD", est(guess || mixed), D.runs ? null : FAILED.runs ? " · 실행 기록을 불러오지 못해 폴더 이름만 보여 줍니다" : " · 실행 이름을 불러오는 중");
  const part = spendPart(), bare = D.spend.unpriced || [];
  const gap = SPEND.q || !list.length ? null : spendGap(list, part.used, part.phase), from = spendFrom(list);
  from ? sum.title = from : sum.removeAttribute("title");
  fill(gaps, gap ? h("p", null, gap) : null,
    bare.length && !SPEND.q && !SPEND.phase ? h("p", { title: bare.join("\n") }, `비용이 적히지 않은 실행 ${bare.length}건은 이 목록에 없습니다.`) : null);
  sum.hidden = table.hidden = !list.length;
  const cut = SPEND.all || list.length <= SPEND_PAGE + 3 ? list.length : SPEND_PAGE, rest = list.slice(cut);
  const more = () => h("tr", { role: "row", class: "rest" }, h("td", { role: "cell", colspan: 6 },
    btn(`나머지 ${rest.length}건 보기`, () => { SPEND.all = true; drawSpendRows(); }, { "data-f": "rest" }), h("span", { class: "muted num" }, `모두 ${spendSum(total(rest))} USD`)));
  keepFocus(table, () => keptRows(rows, [...list.slice(0, cut).map(e => ({ key: `${e.root}/${e.out_dir}`, sig: spendSig(e, max, mixed), build: () => spendRow(e, max, mixed) })),
    ...(rest.length ? [{ key: "rest", sig: `${rest.length} ${spendSum(total(rest))}`, build: more }] : [])], { slice: ROWS_SLICE }),
    near => near && near.closest("tbody") ? near : runsShown(search.querySelector("input")) || table.querySelector("tbody button"));
  fill(none, list.length ? null
    : !all.length ? emptyState("실행별 기록이 없습니다", spendTotal().used > 0 ? "쓴 돈은 원장에 합계만 있습니다." : "Modal 실행이 끝나면 여기에 하나씩 나옵니다.")
    : SPEND.q ? emptyState("찾는 실행이 없습니다", null, btn("찾는 말 지우기", () => { const i = search.querySelector("input"); i.value = SPEND.q = ""; drawSpendDetail(); i.focus(); }))
    : emptyState(`${spendPhase(SPEND.phase)} 단계로 적힌 실행이 없습니다`, [part.from === "원장" && part.used > 0 ? `원장에는 이 단계의 합계 ${spendSum(part.used)} USD만 있습니다.` : null,
      all.some(spendIn(SPEND_NONE)) ? "단계가 적히지 않은 실행은 [미지정]에 있습니다." : null].filter(Boolean).join(" ") || null));
}

function drawSpendTime() {
  const { plot, legend, aside, time, chart } = SPEND.ui, all = SPEND.rows, key = SPEND.phase, p = spendPart();
  const line = SPEND.line = spendTimeline(all.filter(spendIn(key)), p.used);
  // a line needs two dated runs; drawn once for a phase it stays. A search is about its runs
  if (line.points.length > 1) SPEND.charted.add(key);
  const drawn = line.points.length > 0 && SPEND.charted.has(key);
  chart.hidden = !drawn;
  const w = plot.clientWidth, H = w < 560 ? 190 : w < 1100 ? 220 : 270, pts = line.points;  // a wide window has a taller line, too
  SPEND.width = w;
  // all of it estimated: said here once; else the line says it of the run that is read
  SPEND.guess = pts.length > 0 && pts.every(q => q.e.estimate);
  fill(legend, `날짜가 있는 실행의 ${line.estimate ? "추정 " : ""}누적 지출, USD`);
  const beside = spendRest(D.spend, line, key, p.estimate);
  aside.hidden = !beside.length;
  time.hidden = !!SPEND.q || (!drawn && (!beside.length || !line.points.length));
  time.classList.toggle("alone", !drawn);
  fill(aside, beside.map(b => h("div", null, h("p", { class: "label" }, b.name), h("p", { class: "sum num" }, h("b", null, spendSum(b.usd)), " USD", est(b.estimate)), b.text ? h("p", { class: "why" }, b.text) : null)));
  if (!drawn || !w) return;  // drawn by the observer when the view is shown
  const total = pts[pts.length - 1].total, top = Math.max(total, 0.001), step = spendStep(top, 5), yMax = top * 1.14;
  const first = pts[0].t, last = pts[pts.length - 1].t, span = Math.max(last - first, DAY / 2), now = Date.now();
  const x0 = first - span * 0.04, x1 = now > last && now - last < Math.max(span, 2 * DAY) ? now : last + span * 0.04;
  const L = 36, R = 52, T = 18, B = 26, x = t => L + (t - x0) / (x1 - x0) * (w - L - R), y = v => T + (1 - v / yMax) * (H - T - B);
  const g = svg("svg", { width: w, height: H, viewBox: `0 0 ${w} ${H}`, "aria-hidden": "true" });
  const text = (cls, tx, ty, words, anchor = "start") => { const el = svg("text", { class: cls, x: tx, y: ty, "text-anchor": anchor }); el.textContent = words; g.append(el); };
  const rule = (cls, a, b, c, d) => g.append(svg("line", { class: cls, x1: a, y1: b, x2: c, y2: d }));
  for (let k = 0; k * step <= yMax + 1e-9; k++) { rule("grid", L, y(k * step), w - R, y(k * step)); text("tick", L - 8, y(k * step) + 4, fmtUsd(k * step, step < 1 ? 1 + (step < 0.1) : 0), "end"); }
  for (const [t, words] of spendTicks(x0, x1, Math.max(2, Math.floor((w - L - R) / 72)))) { rule("grid", x(t), H - B, x(t), H - B + 4); text("tick", x(t), H - 6, words, "middle"); }
  const path = pts.reduce((d, q) => d + `H${x(q.t).toFixed(1)}V${y(q.total).toFixed(1)}`, `M${L} ${y(0).toFixed(1)}`) + `H${w - R}`;
  g.append(svg("path", { class: "wash", d: `${path}V${y(0)}H${L}Z` }));
  g.append(svg("path", { class: "line", d: path }));
  SPEND.cross = svg("line", { class: "cross", y1: T, y2: H - B, x1: 0, x2: 0 });
  SPEND.dot = svg("rect", { class: "dot", width: 10, height: 10 });
  g.append(SPEND.cross, SPEND.dot);
  text("end", w - R + 8, y(total) + 5, spendSum(total));
  SPEND.x = x; SPEND.y = y;
  plot.setAttribute("aria-label", `${key ? p.phase + ", " : ""}날짜가 있는 실행의 ${line.estimate ? "추정 " : ""}누적 지출 ${spendSum(total)} USD. 화살표 키로 실행을 하나씩 봅니다.`);
  plot.setAttribute("aria-valuemax", pts.length - 1);
  fill(plot, g);
  spendRead(SPEND.at);
}
// Day marks at KST midnight, as many as fit; hours when the runs span less than two of them.
function spendTicks(from, to, n) {
  const off = 9 * 3600e3, make = (step, words) => { const out = []; for (let t = Math.ceil((from + off) / step) * step - off; t <= to; t += step) out.push([t, words(t)]); return out; };
  const span = to - from, days = [1, 2, 3, 7, 14, 30, 60, 90, 180, 365].find(d => span / (d * DAY) <= n) || 730;
  const marks = make(days * DAY, t => SPEND_DAY.format(new Date(t)));
  if (marks.length > 1) return marks;
  const hours = [1, 2, 3, 6, 12].find(v => span / (v * 3600e3) <= n) || 24;
  return make(hours * 3600e3, t => { const v = Math.round((t + off) % DAY / 3600e3); return v ? `${v}시` : SPEND_DAY.format(new Date(t)); });
}
function spendPoint(px) {
  const pts = SPEND.line ? SPEND.line.points : [];
  if (!pts.length || !SPEND.x) return;
  let best = 0;
  pts.forEach((p, i) => { if (Math.abs(SPEND.x(p.t) - px) <= Math.abs(SPEND.x(pts[best].t) - px)) best = i; });
  if (best !== SPEND.at) spendRead(best);
}
function spendRead(i) {  // null: the newest run
  const pts = SPEND.line.points, p = pts[i ?? pts.length - 1];
  SPEND.at = i;
  SPEND.cross.style.display = i == null ? "none" : "";
  for (const k of ["x1", "x2"]) SPEND.cross.setAttribute(k, SPEND.x(p.t));
  SPEND.dot.setAttribute("x", SPEND.x(p.t) - 5);
  SPEND.dot.setAttribute("y", SPEND.y(p.total) - 5);
  SPEND.ui.plot.setAttribute("aria-valuenow", i ?? pts.length - 1);
  SPEND.ui.plot.setAttribute("aria-valuetext", `${i == null ? "마지막 실행 " : ""}${spendWhen(p)}, ${[p.e.title, spendRun(p.e)].filter(Boolean).join(" ")}, ${fmtMoney(p.e.usd)} USD${p.e.estimate ? " 추정" : ""}, 누적 ${spendSum(p.total)} USD`);
  fill(SPEND.ui.read, h("span", null, i == null ? "마지막 실행 " : null, spendWhen(p)), h("span", null, p.e.title ? `${p.e.title} ` : null, h("span", { class: "dir" }, spendRun(p.e))),
    h("span", null, h("b", null, `+${fmtMoney(p.e.usd)}`), " USD", est(p.e.estimate && !SPEND.guess)),
    i == null ? null : h("span", null, "누적 ", h("b", null, spendSum(p.total)), " USD"));  // the newest one's stands at the end of the line
}
command({ id: "spend.search", label: "실행 찾기", view: "spend", key: "/", run: () => { const ui = SPEND.ui, to = ui && (runsShown(ui.search.querySelector("input")) || runsShown(ui.table.querySelector("tbody button"))); if (to) to.focus(); } });
command({ id: "spend.rows", label: "이전, 다음 실행", view: "spend", key: ["ArrowUp", "ArrowDown"] });  // runsArrows
command({ id: "spend.read", label: "누적 지출의 값 읽기", view: "spend", key: ["ArrowLeft", "ArrowRight"] });
fill($("spend"), skeletonLines(3));  // until the first answer
