// trabec research dashboard: Modal 지출.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- Modal 지출: one headline, spend.py's `floor` (the rule the editor's budget checks) -----------
// floor = the larger of (ledger header + editor spend lines the ledger does not list yet) and the
// run records; `led` is the header's own figure, `unrec` the editor spend added to it.
function spendTotal(s = D.spend) {
  const f = s.floor || {}, rec = s.total ? s.total.spent_usd : null, led = s.ledger ? s.ledger.usd : null;
  const used = isNum(f.usd) ? f.usd : null, useLedger = used != null && f.from === "ledger";
  const unrec = (f.unrecorded || []).reduce((a, u) => a + (isNum(u.usd) ? u.usd : 0), 0);
  return { used, cap: s.total ? s.total.cap_usd : null, rec, led, unrec, from: used == null ? null : useLedger ? "원장" : "실행 기록",
           estimate: !useLedger && used != null && !!(s.total && s.total.estimate) };
}
const ledgerNotes = s => ((s.ledger && s.ledger.warnings) || []).map(w => "원장 머리말 일부를 읽지 못했습니다: " + w);
const PHASE_KO = { reserve: "예비", editor: "편집기" };
// Per phase, the larger of its run records and the ledger header's figure for it (the records of
// removed worktrees are gone, so they can fall short), with the source it came from.
function phaseRows(s = D.spend) {
  return (s.phases || []).map(p => {
    const rec = isNum(p.spent_usd) ? p.spent_usd : null, led = isNum(p.ledger_usd) ? p.ledger_usd : null;
    const useLedger = led != null && (rec == null || led >= rec);
    const used = useLedger ? led : rec;
    const from = useLedger ? "원장" : rec != null && p.runs > 0 ? "실행 기록" : null;
    return { phase: PHASE_KO[p.phase] || p.phase, used, cap: isNum(p.cap_usd) ? p.cap_usd : p.ledger_cap_usd ?? null,
             estimate: !useLedger && !!p.estimate, from };
  });
}
function renderSpend() {
  if (!D.spend || !D.spend.total) { section("spend", "Modal 지출", null, quiet("spend") || h("p", { class: "quiet" }, "지출 기록 형식이 맞지 않습니다.")); return; }
  const s = D.spend, t = spendTotal(s);
  const cls = r => r == null ? null : r >= 100 ? "bad" : r >= 80 ? "warn" : null;
  const rt = ratio(t.used, t.cap);
  // the other source, as one small line
  const other = t.from === "원장"
    ? ["실행 기록", isNum(s.total.runs) ? ` ${s.total.runs}건` : "", " 합계 ", fmtUsd(t.rec), " USD", est(isNum(t.rec) && s.total.estimate)]
    : t.from === "실행 기록" ? ["원장 ", fmtUsd(t.led), " USD"] : null;
  if (other && t.from === "원장" && t.unrec > 0) other.push(` · 원장에 아직 없는 편집기 지출 ${fmtSpend(t.unrec)} USD 포함`);
  const ledSrc = s.ledger && s.ledger.source ? s.ledger.source.split("/").slice(-3).join("/") : null;
  const entries = s.entries || [];
  section("spend", "Modal 지출", t.from ? ` ${t.from} 기준` : null, [
    quiet("spend"),
    ledgerNotes(s).map(n => h("p", { class: "quiet" }, n)),
    h("div", { class: "money num" }, h("span", { class: "big" }, fmtUsd(t.used)),
      h("span", { class: "of" }, `/ ${fmtUsd(t.cap, 0)} USD`), est(t.estimate),
      isNum(t.used) && isNum(t.cap) ? h("span", { class: "muted" }, `· 남은 ${fmtUsd(t.cap - t.used)} USD`) : null),
    h("div", { style: "margin-top:6px" }, bar(rt, cls(rt))),
    h("div", { class: "caps" }, phaseRows().map(p => {
      const r = ratio(p.used, p.cap);
      return h("div", { class: "cap" },
        h("div", { class: "lab" }, h("span", null, h("b", null, p.phase), " ", h("span", { class: "muted" }, `상한 ${fmtUsd(p.cap)}`)),
          h("span", { class: "num" }, `${fmtSpend(p.used)} USD · ${fmtPct(r)} %`, est(p.estimate && isNum(p.used) && p.used > 0),
            p.from ? h("span", { class: "muted", title: p.from === "원장" && ledSrc ? "원장: " + s.ledger.source : null }, ` · ${p.from}`) : null)),
        bar(r, cls(r), true));
    })),
    other ? h("div", { class: "foot num", title: ledSrc ? "원장: " + s.ledger.source : null }, other,
      ledSrc && t.from === "실행 기록" ? h("span", { class: "muted" }, ` · ${ledSrc}`) : null) : null,
    entries.length ? (() => {
      const d = h("details", { class: "more", "data-k": "spend-entries" }, h("summary", null, `실행별 내역 ${entries.length}건`),
        h("table", { class: "mini num" }, h("tbody", null, entries.map(e => h("tr", null,
          h("td", { class: "mono" }, String(e.out_dir || "—").replace(/-\d{8}T\d{6}Z$/, "")),
          h("td", { class: "muted" }, e.gpu === "none" ? "CPU " + (e.cpu ?? "") : e.gpu || "—"),
          h("td", { class: "r" }, fmtUsd(e.usd, 4), e.estimate ? " 추정" : ""))))));
      if (OPEN.has("spend-entries")) d.open = true;
      return d;
    })() : null]);
}
