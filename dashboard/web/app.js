// trabec research dashboard: the page wired to the live API.
// The research view is read-only; the 문제 편집 tab (editor.js) exists only when the editor is
// on. Every value from the API reaches the page as a text node or a checked attribute; nothing
// is parsed as HTML (tests/dashboard/test_web.py fails on innerHTML and friends).
"use strict";

const ENDPOINTS = ["state", "runs", "spend", "verdicts", "media", "prs", "scenes"];
const REFRESH_MS = 30000;
const STALE_S = 90;  // no successful answer for this long: the freshness dot turns red
const MAX = 5;       // items shown per group before "N개 더"
const DAY = 86400e3;

const D = {};        // last good body per endpoint (kept when a later request fails)
const FAILED = {};   // endpoint -> error text of the latest failed request
let lastOk = null;
const OPEN = new Set();  // keys of <details> the reader opened, kept across re-renders

// ---- DOM helpers: text only --------------------------------------------------------------------
const $ = id => document.getElementById(id);

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  add(el, kids);
  return el;
}
function add(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false || k === "") continue;
    el.append(k instanceof Node ? k : String(k));  // a string becomes a text node
  }
  return el;
}
const safeHref = u => typeof u === "string" && /^https?:\/\//i.test(u) ? u : null;
const mediaUrl = u => typeof u === "string" && u.startsWith("/files/") && !u.includes("..") ? u : null;

function bar(percent, extraClass, thin) {
  const i = h("i", { class: extraClass || null });
  i.style.width = (percent == null ? 0 : Math.max(0, Math.min(100, percent))) + "%";
  return h("div", { class: "bar" + (thin ? " thin" : "") }, i);
}

// ---- formatting --------------------------------------------------------------------------------
const isNum = v => typeof v === "number" && Number.isFinite(v);
const fmtUsd = (v, d = 2) => isNum(v) ? v.toFixed(d) : "—";
const fmtSpend = v => fmtUsd(v, isNum(v) && v > 0 && v < 0.01 ? 4 : 2);  // 0.0044 is not "0.00"
const fmtPct = v => isNum(v) ? String(Math.round(v)) : "—";
const ratio = (a, b) => isNum(a) && isNum(b) && b > 0 ? Math.max(0, a / b * 100) : null;
const KST = new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", month: "numeric", day: "numeric",
  hour: "2-digit", minute: "2-digit", hour12: false });

// state.json not rewritten for this long: the controller may have stalled (주의, not 고장)
const STALE_H = 6;
const isStale = iso => !!iso && !Number.isNaN(Date.parse(iso)) && Date.now() - Date.parse(iso) > STALE_H * 3600 * 1000;
const FUTURE_S = 120;  // a time further ahead than this is wrong at the source (e.g. KST written as UTC)
const isFuture = iso => Date.parse(iso) - Date.now() > FUTURE_S * 1000;
function ago(iso) {
  const t = Date.parse(iso);
  if (!iso || Number.isNaN(t)) return "—";
  if (isFuture(iso)) return KST.format(new Date(t)) + " (미래 시각)";
  const s = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (s < 60) return s + "초 전";
  if (s < 3600) return Math.round(s / 60) + "분 전";
  if (s < 86400) return Math.round(s / 3600) + "시간 전";
  return Math.round(s / 86400) + "일 전";
}
function when(iso) {  // relative time; the ticker keeps it current without a re-render
  const t = Date.parse(iso);
  if (!iso || Number.isNaN(t)) return "—";
  return h("span", { class: "ago", "data-iso": iso, title: KST.format(new Date(t)) + " KST" }, ago(iso));
}
function tickAges() { for (const el of document.querySelectorAll(".ago[data-iso]")) el.textContent = ago(el.dataset.iso); }
const est = on => on ? [" ", h("span", { class: "est" }, "추정")] : null;

function more(key, items, fn, label) {
  const head = items.slice(0, MAX).map(fn);
  if (items.length <= MAX) return head;
  const d = h("details", { class: "more", "data-k": key }, h("summary", null, `${items.length - MAX}${label}`),
    items.slice(MAX).map((x, j) => fn(x, j + MAX)));
  if (OPEN.has(key)) d.open = true;
  return [...head, d];
}
document.addEventListener("toggle", e => {
  const k = e.target.dataset && e.target.dataset.k;
  if (k) e.target.open ? OPEN.add(k) : OPEN.delete(k);
}, true);

// ---- loading -----------------------------------------------------------------------------------
async function fetchJson(k) {
  const r = await fetch("/api/" + k, { cache: "no-store" });
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.json();
}
async function load() {
  const got = await Promise.allSettled(ENDPOINTS.map(fetchJson));
  got.forEach((g, i) => {
    const k = ENDPOINTS[i];
    if (g.status === "fulfilled" && g.value && typeof g.value === "object") { D[k] = g.value; delete FAILED[k]; }
    else FAILED[k] = g.status === "rejected" ? (g.reason && g.reason.message) || String(g.reason) : "빈 응답";
  });
  if (got.some(g => g.status === "fulfilled")) lastOk = Date.now();
  render();
  openFromHash();
}

// A section shows its own quiet error; one broken section never stops the others.
function section(id, title, sub, body) {
  const el = $(id);
  el.replaceChildren(h("h2", null, title, sub ? h("span", { class: "muted num" }, sub) : null));
  add(el, [body]);
  return el;
}
function quiet(k) {
  if (!FAILED[k]) return null;
  return h("p", { class: "quiet" }, D[k]
    ? `지금 /api/${k} 를 불러오지 못해 마지막 응답을 보여 줍니다 (${FAILED[k]}).`
    : `/api/${k} 를 불러오지 못했습니다 (${FAILED[k]}).`);
}
function guarded(id, title, fn) {
  try { fn(); } catch (err) {
    console.error(id, err);
    const msg = h("p", { class: "quiet" }, "이 칸을 그리지 못했습니다 (" + (err && err.message || err) + ").");
    if (title) section(id, title, null, msg); else $(id).replaceChildren(msg);
  }
}

// ---- header: progress + freshness --------------------------------------------------------------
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
function renderFresh() {
  const el = $("fresh"), box = $("fresh-box");
  if (!lastOk) {
    box.className = "fresh stale";
    el.replaceChildren(h("span", { class: "dot" }), h("b", null, "연결 안 됨"));
    return;
  }
  const s = Math.round((Date.now() - lastOk) / 1000), stale = s > STALE_S;
  box.className = "fresh" + (stale ? " stale" : "");
  // "화면 갱신" is this page's last answer; the progress, lanes and decisions are as old as
  // state.json's own updated_at, said on the next line (amber once it is STALE_H hours old)
  const at = D.state && D.state.data ? D.state.data.updated_at : null;
  el.replaceChildren(h("span", { class: "dot" }), h("b", { class: "num" }, `화면 갱신 ${s}초 전`), h("br"),
    at ? h("span", { class: isStale(at) ? null : "muted", style: isStale(at) ? "color:var(--warn-ink)" : null, title: "state.json 의 updated_at" }, "진행 기록 ", when(at), " · ") : null,
    h("span", { class: "muted" }, stale ? "서버 응답 없음" : "화면은 30초마다 자동 갱신"));
}

// ---- 내가 정할 것 (focal) ------------------------------------------------------------------------
// Scenes an agent wrote that no person has confirmed yet (/api/scenes) sit with the decisions.
// Read-only: the page shows the CLI command that prints the conditions; confirming is done there.
const SCENE_STATE = { unconfirmed: "아직 아무도 확인하지 않음", stale: "확인한 뒤 조건이 바뀜", unknown: "확인 여부를 여기서 알 수 없음" };
const pendingScenes = () => ((D.scenes && D.scenes.scenes) || []).filter(s => s && s.needs_confirmation);
function sceneItem(s) {
  const others = s.also_in && s.also_in.length ? ` 외 ${s.also_in.length}곳` : "";
  return h("li", null, h("div", { class: "n num" }, "!"), h("div", null,
    h("div", { class: "t" }, h("span", { class: "vbadge need", title: "에이전트가 쓴 경계 조건입니다. 사람이 한 번 확인해야 최적화에 쓰입니다." }, "확인 필요"), " ", s.name, " 조건"),
    h("div", { class: "d" }, `${SCENE_STATE[s.state] || s.state} · ${s.root}/${s.path}${others}`),
    s.said ? h("div", { class: "d" }, "요청: ", s.said) : null,
    s.assumed ? h("div", { class: "d" }, `에이전트가 가정한 값 ${s.assumed}개`) : null,
    s.command ? h("div", { class: "cmdrow" }, h("code", { class: "cmd" }, s.command), copyButton(s.command)) : null));
}
// [복사]: the command to the clipboard. The <이름> placeholder stays: the person who confirms types
// their own name (--by), which no page fills in for them. Without a clipboard (an http page, an
// old browser) the command's text is selected instead, for Ctrl+C.
function copyButton(text) {
  const b = h("button", { type: "button", class: "copy", "aria-label": "명령 복사" }, "복사");
  b.addEventListener("click", async () => {
    let ok = false;
    try { if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); ok = true; } }
    catch (e) { ok = false; }
    if (!ok) {
      const code = b.parentElement && b.parentElement.querySelector("code");
      if (code) { const r = document.createRange(); r.selectNodeContents(code); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r); }
    }
    b.textContent = ok ? "복사했습니다" : "선택했습니다 — Ctrl+C";
    setTimeout(() => { b.textContent = "복사"; }, 2500);
  });
  return b;
}
function sceneBlock(scenes) {
  if (!scenes.length) return null;
  return [h("h3", { class: "subh" }, "조건 확인 ", h("span", { class: "muted num" }, `${scenes.length}건`)),
    h("ul", { class: "dlist" }, more("scenes", scenes, sceneItem, "건 더"))];
}
function renderDecisions() {
  const el = $("decide");
  const items = D.state && D.state.data ? D.state.data.decisions_pending || [] : null;
  const scenes = pendingScenes();
  el.className = "card decide" + ((items && items.length) || scenes.length ? " has" : "");
  if (!items) {
    section("decide", "내가 정할 것", null, [quiet("state") ||
      h("p", { class: "quiet" }, "state.json 을 읽지 못했습니다" + (D.state && D.state.errors && D.state.errors.length ? ": " + D.state.errors.join("; ") : ".")),
      sceneBlock(scenes)]);
    return;
  }
  if (!items.length) {
    section("decide", "내가 정할 것", scenes.length ? ` ${scenes.length}건` : null, [quiet("state"), scenes.length ? sceneBlock(scenes)
      : h("div", { class: "none" }, h("div", { class: "word" }, "없음"),
        h("p", null, "지금 정할 것이 없습니다.", h("br"), h("span", { class: "muted" }, "작업은 에이전트가 진행 중입니다.")))]);
    return;
  }
  const item = (d, i) => {
    const href = safeHref(d.link);
    return h("li", null, h("div", { class: "n num" }, String(i + 1)), h("div", null,
      h("div", { class: "t" }, d.title),
      d.detail ? h("div", { class: "d" }, d.detail) : null,
      d.options && d.options.length ? h("div", { class: "opts", "aria-label": "선택지" }, d.options.map(o => h("span", { class: "opt" }, o))) : null,
      href ? h("a", { class: "go", href, target: "_blank", rel: "noopener noreferrer" }, "자세히 보기 ↗") : null,
      d.since ? h("div", { class: "since" }, "기다린 지 ", when(d.since)) : null));
  };
  section("decide", "내가 정할 것", ` ${items.length + scenes.length}건`, [quiet("state"),
    h("ol", { class: "dlist" }, more("decide", items, item, "건 더")), sceneBlock(scenes)]);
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
const SVG = "http://www.w3.org/2000/svg";
function svg(tag, attrs) {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
  return el;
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

// ---- 그림·영상 + lightbox -----------------------------------------------------------------------
let cur = 0;  // lightbox position; media.js draws the library and defines renderMedia and openLb
function setupLightbox() {
  const lb = $("lb");
  lb.addEventListener("click", e => { if (e.target === lb) lb.close(); });
  lb.addEventListener("close", () => $("lb-media").replaceChildren());
  $("lb-close").addEventListener("click", () => lb.close());
  $("lb-prev").addEventListener("click", () => openLb(cur - 1));
  $("lb-next").addEventListener("click", () => openLb(cur + 1));
  document.addEventListener("keydown", e => {
    if (!lb.open) return;
    if (e.key === "ArrowLeft") openLb(cur - 1);
    if (e.key === "ArrowRight") openLb(cur + 1);
  });
  // phones: swipe left/right inside the lightbox
  let x0 = null;
  lb.addEventListener("touchstart", e => { x0 = e.touches[0].clientX; }, { passive: true });
  lb.addEventListener("touchend", e => {
    if (x0 == null) return;
    const dx = e.changedTouches[0].clientX - x0; x0 = null;
    if (Math.abs(dx) > 50) openLb(cur + (dx < 0 ? 1 : -1));
  });
}

// ---- 3D 보기: a run's design.stl with its scene.json (viewer3d.js, loaded on first use) ---------
const LAYERS = ["loads", "supports", "uncertainty", "solid", "void", "heat"];  // viewer3d.js LAYERS
let VIEWER = null, V3D_RUN = null, hashDone = false;
function v3dState(state) { $("v3d").dataset.state = state; }
// The layers on and drawn, on the dialog (data-layers, read by the tests) like on the stage.
function v3dLayers() { $("v3d").dataset.layers = VIEWER ? VIEWER.shown().join(",") : ""; }
// "#3d=<run id>&layers=<a,b>": the run id (encoded, so a "&" in it is %26) and the layer list,
// null when the address names no layers.
function parseViewHash(hash) {
  const m = /^#3d=([^&]+)(?:&layers=([^&]*))?$/.exec(hash);
  if (!m) return null;
  let id;
  try { id = decodeURIComponent(m[1]); } catch (e) { return null; }
  const layers = m[2] == null ? null : m[2].split(",").filter(k => LAYERS.includes(k));
  return { id, layers };
}
function viewHash(r) {
  return "#3d=" + encodeURIComponent(r.id) + (VIEWER ? "&layers=" + LAYERS.filter(k => VIEWER.layers[k]).join(",") : "");
}
function v3dError(text) {
  if (VIEWER) VIEWER.message(text, "err");
  else $("v3d-stage").replaceChildren(h("div", { class: "v3d-msg err" }, text));
  v3dState("error");
}
async function ensureViewer() {
  if (VIEWER) return VIEWER;
  const mod = await import("./viewer3d.js");
  try { VIEWER = new mod.Viewer($("v3d-stage")); }
  catch (e) { throw new Error("3D 화면을 만들지 못했습니다. 이 브라우저에서 WebGL 을 쓸 수 없습니다."); }
  return VIEWER;
}
function setLayerButtons(info) {
  for (const k of LAYERS) {
    const b = $("v3d-" + k);
    const refused = info.refused && info.refused[k];
    b.disabled = !info.has[k] || !!refused;
    b.setAttribute("aria-pressed", String(VIEWER.drawn(k)));
    b.title = refused ? `셀이 ${refused.toLocaleString("ko-KR")}칸으로 많아 그리지 않았습니다.`
      : info.has[k] ? "" : info.scene ? "이 조건에는 없습니다." : "조건 기록 없음";
  }
  v3dLayers();
}
async function open3d(r, layers = null) {  // layers: the ones to switch on (from the address)
  const dlg = $("v3d");
  stopLive();
  V3D_RUN = r;
  v3dState("loading");
  dlg.dataset.scene = "";
  dlg.dataset.layers = "";
  $("v3d-title").textContent = runTitle(r);
  const nr = notResult(r);
  // never "verified": only what the run's records and the gallery's rule say
  $("v3d-badges").replaceChildren(...[nr ? verChip(nr) : null, ...flagBadges(r)].filter(Boolean));
  for (const k of LAYERS) $("v3d-" + k).disabled = true;
  const mb = isNum(r.design.bytes) ? (r.design.bytes / 1e6).toFixed(2) + " MB" : "—";
  $("v3d-foot").replaceChildren(h("span", { class: "mono" }, `${r.root}/${r.design.path}`), ` · ${mb}`);
  if (!dlg.open) dlg.showModal();
  try { history.replaceState(null, "", "#3d=" + encodeURIComponent(r.id) + (layers ? "&layers=" + layers.join(",") : "")); } catch (e) { /* file: or sandbox */ }
  let info;
  try {
    await ensureViewer();
    if (layers) VIEWER.setLayers(layers);
    // the address names the layers the viewer now shows (an earlier run's choice, or the link's)
    if (V3D_RUN === r) try { history.replaceState(null, "", viewHash(r)); } catch (e) { /* file: or sandbox */ }
    info = await VIEWER.load(r);
  } catch (e) {
    if (V3D_RUN === r) v3dError((e && e.message) || String(e));
    return;
  }
  if (V3D_RUN !== r || !info) return;  // another run was opened meanwhile
  setLayerButtons(info);
  const parts = [];
  if (info.stl) parts.push(`삼각형 ${info.stl.triangles.toLocaleString("ko-KR")}개`, `불러오기 ${info.stl.seconds.toFixed(2)}초`);
  parts.push(info.scene ? "조건: scene.json" : info.sceneError ? "조건 오류" : "조건 기록 없음");
  $("v3d-foot").append(" · " + parts.join(" · "));
  dlg.dataset.scene = info.scene ? "drawn" : info.sceneError ? "error" : "none";
  v3dState(info.stl ? "ready" : "refused");
}
function openFromHash() {  // #3d=<run id>: open that run's view once, e.g. from a shared link
  if (hashDone || !D.runs || !Array.isArray(D.runs.runs)) return;
  hashDone = true;
  const v = parseViewHash(location.hash);
  if (!v) return;
  const r = D.runs.runs.find(x => runIds(x).includes(v.id) && x.design);
  if (r) open3d(r, v.layers);
}
function setup3d() {
  const dlg = $("v3d");
  for (const k of LAYERS) {
    const b = $("v3d-" + k);
    b.addEventListener("click", () => {
      if (!VIEWER) return;
      const on = b.getAttribute("aria-pressed") !== "true";
      b.setAttribute("aria-pressed", String(on));
      VIEWER.setLayer(k, on);
      v3dLayers();
      if (V3D_RUN && !LIVE_RUN) try { history.replaceState(null, "", viewHash(V3D_RUN)); } catch (e) { /* ignore */ }
    });
  }
  $("v3d-reset").addEventListener("click", () => VIEWER && VIEWER.reset());
  $("v3d-close").addEventListener("click", () => dlg.close());
  $("v3d-thr").addEventListener("input", () => {
    const t = threshold();
    $("v3d-thr-v").textContent = t.toFixed(2);
    if (VIEWER && LIVE_RUN) { VIEWER.setThreshold(t); if (LIVE_LAST) showLive(LIVE_LAST); }
  });
  dlg.addEventListener("close", () => {
    stopLive();
    V3D_RUN = null;
    try { history.replaceState(null, "", location.pathname + location.search); } catch (e) { /* ignore */ }
  });
  const retheme = () => { if (VIEWER) VIEWER.theme(); };
  $("theme").addEventListener("click", retheme);
  if (window.matchMedia) window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", retheme);
}

// ---- 실시간: running optimisations (trabec p0 run --live), shown while they run ------------------
// A short poll: /api/live every LIVE_LIST_MS for the list, and while a live view is open its frame
// every LIVE_FRAME_MS; the density is fetched only when the frame names a new one. Every live
// frame carries a "결과 아님" badge from liveBadge: an unfinished shape is never shown as a result,
// and a run that ended or stopped is never called 진행 중.
const LIVE_LIST_MS = 5000, LIVE_FRAME_MS = 500;
// a run that stopped writing frames: read again slowly (it may go on)
const LIVE_IDLE_MS = 10000;
const LIVE_LABEL = "진행 중 — 결과 아님";
let LIVE = null, LIVE_RUN = null, LIVE_TIMER = null, LIVE_RHO = null, LIVE_LAST = null, liveHashDone = false;
let LIVE_TOKEN = 0;  // one tick chain per opened view: a tick of an earlier open stops itself
const liveUrl = u => typeof u === "string" && u.startsWith("/api/live/") && !u.includes("..") ? u : null;
const threshold = () => Math.min(0.95, Math.max(0.05, Number($("v3d-thr").value) || 0.5));
const g4 = (v, d = 4) => isNum(v) ? String(Number(v.toPrecision(d))) : "—";
function liveStat(f) {
  return [`단계 ${f.step}`, `J ${g4(f.J)}`, `β ${g4(f.beta, 3)}`, isNum(f.change) ? `변화 ${f.change.toFixed(3)}` : null]
    .filter(Boolean).join(" · ");
}
// The live view's badge, from the frame: 진행 중 only while the run writes frames; a final frame
// says the optimisation ended, a silent run that it stopped. None of them is a result.
function liveBadge(f) {
  if (!f) return { key: "wait", short: "결과 아님", text: "결과 아님", tip: "아직 프레임을 읽지 않았습니다. 실시간 모양은 결과가 아닙니다." };
  if (f.final) return { key: "ended", short: "최적화 끝", text: "최적화 끝 — 결과 아님",
    tip: "최적화가 끝난 마지막 밀도입니다. 0/1 설계와 그 평가는 실행이 끝나면 '3D 보기'에서 봅니다." };
  if (!f.live) return { key: "stopped", short: "멈춤", text: "멈춤 — 결과 아님", tip: "실행이 한동안 새 프레임을 쓰지 않았습니다. 마지막 밀도이며 결과가 아닙니다." };
  return { key: "live", short: "진행 중", text: LIVE_LABEL, tip: "최적화 중인 모양입니다. 0/1 설계도, 평가된 결과도 아닙니다." };
}
// The wait before the next frame read in ms, or null: none after the final frame.
function liveDelay(f) {
  if (f && f.final) return null;
  return f && !f.live ? LIVE_IDLE_MS : LIVE_FRAME_MS;
}
// The wait after the n-th failed read in a row: doubling from LIVE_FRAME_MS up to LIVE_IDLE_MS.
function liveRetry(n) {
  return Math.min(LIVE_IDLE_MS, LIVE_FRAME_MS * 2 ** Math.max(1, n));
}
// The footer's words for the wait in use (null: the final frame, no more reads).
function liveEvery(ms) {
  return ms == null ? "마지막 프레임 · 더 읽지 않음" : `${ms / 1000}초마다 확인`;
}
function liveBadgeEl(f, small) {
  const b = liveBadge(f);
  return h("span", { class: "vbadge " + (b.key === "live" ? "live" : b.key === "wait" ? "wait" : "ended"), title: b.tip }, small ? b.short : b.text);
}
function liveState(f) {
  if (f.final) return "최적화 끝 · 0/1 설계와 평가는 실행이 끝나면 '3D 보기'에서";
  if (!f.live) return `멈춤 · 마지막 기록 ${Math.round(f.age_seconds)}초 전`;
  return "최적화 중";
}
async function loadLive() {
  try {
    const r = await fetch("/api/live", { cache: "no-store" });
    if (!r.ok) throw new Error("HTTP " + r.status);
    LIVE = await r.json();
  } catch (e) { LIVE = LIVE || null; }  // the list is a bonus: a failed poll keeps the last one
  guarded("live", "실시간", renderLive);
  openLiveFromHash();
}
function renderLive() {
  const list = LIVE && Array.isArray(LIVE.live) ? LIVE.live : [];
  $("live-row").hidden = !list.length;
  if (!list.length) { $("live").replaceChildren(); return; }
  section("live", "실시간", ` ${list.length}건 · 결과 아님`, list.map(r => h("div", { class: "liverun" },
    h("div", null, liveBadgeEl(r, true)),
    h("div", { style: "min-width:0" },
      h("div", { class: "ttl" }, r.run || r.path, " ",
        h("button", { type: "button", class: "v3d-btn", onclick: () => openLive(r), title: "최적화 중인 모양을 3D 로 봅니다 (결과 아님)" }, "실시간 보기")),
      h("div", { class: "meta" }, liveStat(r), " · ", liveState(r), " · ", `${Math.round(r.age_seconds)}초 전 갱신`, " · ",
        h("span", { class: "mono" }, `${r.root}/${r.path}`))))));
}
function stopLive() {
  LIVE_TOKEN++;
  LIVE_RUN = null;
  LIVE_RHO = null;
  LIVE_LAST = null;
  clearTimeout(LIVE_TIMER);
  $("v3d-live").hidden = true;
  delete $("v3d").dataset.mode;
  delete $("v3d").dataset.step;
}
function showLive(f) {
  const shown = VIEWER && VIEWER.live ? VIEWER.live.shown : null;
  $("v3d-live-stat").textContent = [liveStat(f), liveState(f),
    shown != null ? `${shown.toLocaleString("ko-KR")}칸 ≥ ${threshold().toFixed(2)}` : null].filter(Boolean).join(" · ");
}
async function openLive(r) {
  const dlg = $("v3d");
  stopLive();
  V3D_RUN = r;
  LIVE_RUN = r;
  const token = LIVE_TOKEN;
  v3dState("loading");
  dlg.dataset.mode = "live";
  dlg.dataset.scene = "";
  dlg.dataset.layers = "";
  $("v3d-title").textContent = r.run || r.path || "실시간";
  $("v3d-badges").replaceChildren(liveBadgeEl(r.step != null ? r : null));
  $("v3d-live-badge").replaceChildren(liveBadgeEl(r.step != null ? r : null));
  $("v3d-live").hidden = false;
  $("v3d-live-stat").textContent = "첫 프레임을 기다리는 중…";
  for (const k of LAYERS) $("v3d-" + k).disabled = true;
  $("v3d-foot").replaceChildren(h("span", { class: "mono" }, `${r.root || ""}/${r.path || ""}`), " · 실시간 (",
    h("span", { id: "v3d-every" }, liveEvery(LIVE_FRAME_MS)), ") · 밀도 기준 이상인 칸의 겉면만 그립니다");
  if (!dlg.open) dlg.showModal();
  try { history.replaceState(null, "", "#live=" + encodeURIComponent(r.id)); } catch (e) { /* file: or sandbox */ }
  let info;
  try {
    await ensureViewer();
    info = await VIEWER.loadLive(r);
    if (info) VIEWER.setThreshold(threshold());
  } catch (e) {
    if (LIVE_RUN === r) v3dError((e && e.message) || String(e));
    return;
  }
  if (LIVE_RUN !== r || token !== LIVE_TOKEN || !info) return;
  setLayerButtons(info);
  dlg.dataset.scene = info.scene ? "drawn" : info.sceneError ? "error" : "none";
  liveTick(r, token);
}
async function liveTick(r, token, fails = 0) {  // fails: failed reads in a row before this one
  const mine = () => LIVE_RUN === r && token === LIVE_TOKEN;
  // the last read sets the wait: slower once silent or failing, none after the final frame
  let wait = LIVE_FRAME_MS, misses = 0;
  const schedule = () => {
    if (!mine()) return;
    const every = $("v3d-every");
    if (every) every.textContent = liveEvery(wait);
    if (wait != null) LIVE_TIMER = setTimeout(() => liveTick(r, token, misses), wait);
  };
  if (!mine()) return;
  try {
    const url = liveUrl(r.frame_url);
    if (!url) throw new Error("실시간 주소가 올바르지 않습니다.");
    const fr = await fetch(url, { cache: "no-store" });
    let f = null;
    try { f = await fr.json(); } catch (e) { throw new Error(`HTTP ${fr.status}`); }
    if (!mine()) return;
    if (!fr.ok) throw new Error((f && f.error) || `HTTP ${fr.status}`);
    if (f.rho_file !== LIVE_RHO) {
      const ru = liveUrl(f.rho_url);
      const rr = ru ? await fetch(ru, { cache: "no-store" }) : null;
      if (rr && rr.ok) {  // a density replaced meanwhile (404) is skipped; the next frame names its own
        const bytes = new Uint8Array(await rr.arrayBuffer());
        if (!mine()) return;
        VIEWER.updateLive(f, bytes);
        LIVE_RHO = f.rho_file;
        $("v3d").dataset.step = String(f.step);
        v3dState("live");
      } else {  // replaced meanwhile, an error status or a bad URL: back off as after a failed frame
        misses = fails + 1;
        wait = liveRetry(misses);
        return schedule();
      }
    }
    LIVE_LAST = f;
    showLive(f);  // only a frame whose density is the one drawn
    $("v3d-badges").replaceChildren(liveBadgeEl(f));
    $("v3d-live-badge").replaceChildren(liveBadgeEl(f));
    wait = liveDelay(f);
  } catch (e) {
    misses = fails + 1;
    wait = liveRetry(misses);
    if (mine()) $("v3d-live-stat").textContent = `실시간 기록을 읽지 못했습니다 (${(e && e.message) || e}). ${wait / 1000}초 뒤 다시 시도합니다.`;
  }
  schedule();
}
function openLiveFromHash() {  // #live=<run id>: open that run's live view once
  if (liveHashDone || !LIVE) return;
  liveHashDone = true;
  const m = /^#live=(.+)$/.exec(location.hash);
  if (!m) return;
  let id;
  try { id = decodeURIComponent(m[1]); } catch (e) { return; }
  const found = (LIVE.live || []).find(x => x.id === id);
  const [root, ...rest] = id.split("/");
  openLive(found || { id, root, path: rest.join("/"), run: null, scene: null,
    frame_url: "/api/live/frame?run=" + encodeURIComponent(id) });  // a stopped run: its last frame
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

// ---- tabs: 연구 현황 / 문제 편집 ------------------------------------------------------------------
// The editor tab appears only when GET /api/editor/whoami answers 200 (the editor is on); its
// script (editor.js, which brings the 3D viewer) is loaded the first time the tab opens.
let EDITOR = null;
function showTab(name, who) {
  const ed = name === "editor";
  $("research").hidden = ed;
  $("editor").hidden = !ed;
  $("tab-research").setAttribute("aria-selected", String(!ed));
  $("tab-editor").setAttribute("aria-selected", String(ed));
  $("tab-research").tabIndex = ed ? -1 : 0;  // one tab stop per tab list; arrows move within it
  $("tab-editor").tabIndex = ed ? 0 : -1;
  document.body.dataset.tab = name;
  try {
    if (ed && !location.hash.startsWith("#editor")) history.replaceState(null, "", "#editor");
    if (!ed && location.hash.startsWith("#editor")) history.replaceState(null, "", location.pathname + location.search);
  } catch (e) { /* file: or sandbox */ }
  if (ed && !EDITOR) {
    EDITOR = import("./editor.js").then(m => m.mount($("editor"), who)).catch(err => {
      console.error("editor", err);
      EDITOR = null;
      $("editor").dataset.state = "error";
      $("editor").replaceChildren(h("p", { class: "card err" }, "편집기를 불러오지 못했습니다 (" + ((err && err.message) || err) + ")."));
    });
  }
}
// Arrow keys, Home and End within any tab list (the page's two tabs, the media library's project
// tabs): the next visible tab is selected (clicked) and focused. A list drawn again by the click
// keeps its tab ids, so the focus finds the new element.
const TAB_KEYS = new Set(["ArrowLeft", "ArrowRight", "Home", "End"]);
function tabKeys(e) {
  const tab = e.target && e.target.closest && e.target.closest('[role="tab"]');
  if (!tab || !TAB_KEYS.has(e.key) || e.altKey || e.ctrlKey || e.metaKey) return;
  const list = tab.closest('[role="tablist"]');
  const tabs = list ? [...list.querySelectorAll('[role="tab"]')].filter(t => !t.hidden && !t.disabled) : [];
  const i = tabs.indexOf(tab);
  if (i < 0 || tabs.length < 2) return;
  const j = e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : (i + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
  e.preventDefault();
  const next = tabs[j], id = next.id;
  next.click();
  const now = (id && document.getElementById(id)) || next;
  if (now.focus) now.focus();
}
document.addEventListener("keydown", tabKeys);
async function setupTabs() {
  let r;
  try { r = await fetch("/api/editor/whoami", { cache: "no-store" }); } catch (e) { return; }
  if (r.status === 200) {
    let who = {};
    try { who = await r.json(); } catch (e) { /* the tab still opens; POSTs will say why they fail */ }
    $("tabs").hidden = false;
    $("tab-editor").hidden = false;
    $("tab-editor").tabIndex = -1;
    $("tab-research").addEventListener("click", () => showTab("research", who));
    $("tab-editor").addEventListener("click", () => showTab("editor", who));
    if (/^#editor(=|$)/.test(location.hash)) showTab("editor", who);
  }
}

// ---- theme ---------------------------------------------------------------------------------------
const THEMES = ["auto", "light", "dark"], THEME_LAB = { auto: "테마 자동", light: "밝게", dark: "어둡게" };
function setupTheme() {
  const btn = $("theme");
  const show = t => { btn.textContent = THEME_LAB[t]; };
  let t = document.documentElement.dataset.theme || "auto";
  show(t);
  btn.addEventListener("click", () => {
    t = THEMES[(THEMES.indexOf(t) + 1) % THEMES.length];
    if (t === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t;
    try { t === "auto" ? localStorage.removeItem("trabec-theme") : localStorage.setItem("trabec-theme", t); } catch (e) { /* private mode */ }
    show(t);
  });
}

// ---- go ------------------------------------------------------------------------------------------
function render() {
  guarded("progress", "", renderProgress);
  renderFresh();
  guarded("decide", "내가 정할 것", renderDecisions);
  guarded("health", "이상 여부", renderHealth);
  guarded("lanes", "작업 갈래", renderLanes);
  guarded("spend", "Modal 지출", renderSpend);
  guarded("runs", "최근 실행", renderRuns);
  guarded("verdicts", "판정 Q1–Q4", renderVerdicts);
  guarded("media", "그림·영상", renderMedia);
}
setupTheme();
setupLightbox();
setup3d();
setupTabs();
load();
setInterval(load, REFRESH_MS);
loadLive();
setInterval(loadLive, LIVE_LIST_MS);
setInterval(() => { renderFresh(); tickAges(); }, 1000);
