// trabec research dashboard: 내가 정할 것: pending decisions and scenes that wait for a person.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- 내가 정할 것 --------------------------------------------------------------------------------
// The view only reads. A decision is answered in the agent's own session, and a scene an agent
// wrote (/api/scenes) is confirmed by the CLI command shown with it.
// Everything is built once: a refresh redraws a part only when what it shows has changed, so the
// reader keeps the focus, the typed search, the open groups and the chosen scene.
const SCENE_STATE = { unconfirmed: "아직 확인 안 함", stale: "조건이 바뀜", unknown: "알 수 없음" };
const SCENE_NOTE = {
  unconfirmed: "아직 아무도 확인하지 않았습니다.",
  stale: "확인을 받은 뒤에 조건이 바뀌었습니다. 다시 확인해야 합니다.",
  unknown: "확인 기록은 있지만 그 뒤로 조건이 바뀌었는지 이 화면에서는 계산하지 못했습니다. 아래 명령을 실행하면 알 수 있습니다.",
};
const SAID_MAX = 200;  // = scenes.MAX_SAID: a request this long was cut by the server
const INBOX = {
  q: "", state: pref("inbox.state", "all"), folder: pref("inbox.folder", "all"),
  open: new Set(), key: null, drawn: {}, el: null,
};
const pendingScenes = () => ((D.scenes && D.scenes.scenes) || []).filter(s => s && s.needs_confirmation);

// ---- scenes: pure helpers (tests/dashboard/test_inbox_js.py) ----
const inboxKey = s => s.root + "/" + s.path;
const inboxFile = path => path.slice(path.lastIndexOf("/") + 1);
const inboxFolder = p => (p.root + "/" + p.path).replace(/\/[^/]*$/, "");
const inboxPlaces = s => [{ root: s.root, path: s.path }, ...(s.also_in || [])];
function inboxSaid(s) {  // an edit's request is recorded as "edit: ..."
  if (!s.said) return { label: "요청", text: null };
  const edit = /^edit:\s*/i.exec(s.said);
  return { label: edit ? "수정 요청" : "요청", text: s.said.slice(edit ? edit[0].length : 0) + (s.said.length >= SAID_MAX ? "…" : "") };
}
function inboxMatch(s, { q, state, folder }) {
  if (state !== "all" && s.state !== state) return false;
  if (folder !== "all" && !inboxPlaces(s).some(p => inboxFolder(p) === folder)) return false;
  const text = [s.name, s.said, ...inboxPlaces(s).map(p => p.root + "/" + p.path)].join("\n").toLowerCase();
  return q.toLowerCase().split(/\s+/).every(w => text.includes(w));
}
// One group per problem name, the newest scene first in it and the group with the newest first.
function inboxGroups(scenes) {
  const at = s => Date.parse(s.modified_at) || 0;
  const by = new Map();
  for (const s of [...scenes].sort((a, b) => at(b) - at(a) || inboxKey(a).localeCompare(inboxKey(b)))) {
    if (!by.has(s.name)) by.set(s.name, []);
    by.get(s.name).push(s);
  }
  return [...by].map(([name, items]) => ({ name, items }));
}

// ---- copy ----
// [복사]: the command to the clipboard. The <이름> placeholder stays: the person who confirms types
// their own name (--by), which no page fills in for them. Without a clipboard (an http page, an
// old browser) the command's text is selected instead, for Ctrl+C.
function copyButton(text) {
  const face = label => [glyph(label === "복사했습니다" ? "check" : "copy"), label];
  const b = h("button", { type: "button", class: "btn copy", "aria-label": "명령 복사", title: "명령 복사 (c)" }, face("복사"));
  b.addEventListener("click", async () => {
    let ok = false;
    try { if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); ok = true; } }
    catch (e) { ok = false; }
    if (!ok) {
      const code = b.parentElement && b.parentElement.querySelector("code");
      if (code) { const r = document.createRange(); r.selectNodeContents(code); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r); }
    }
    fill(b, face(ok ? "복사했습니다" : "Ctrl+C를 누르세요"));
    setTimeout(() => fill(b, face("복사")), 2500);
  });
  return b;
}

// ---- one scene ----
const sceneMark = (state, n) => state === "unconfirmed" ? null : h("span", { class: "inbox-mark" }, SCENE_STATE[state] || state, n > 1 ? ` ${n}` : null);
function sceneDetail(s, inDrawer) {
  const said = inboxSaid(s), copies = s.also_in || [];
  const place = p => h("li", null, h("span", { class: "muted" }, p.root + "/"), p.path);
  return [
    h("div", { class: "inbox-who" }, inDrawer ? null : h("h3", null, s.name), h("span", { class: "vbadge need" }, "확인 필요"), sceneMark(s.state)),
    h("p", { class: "inbox-note" }, SCENE_NOTE[s.state] || s.state),
    h("div", { class: "inbox-said" }, h("span", { class: "muted" }, said.label),
      said.text ? h("p", { class: said.text.length > 90 ? "long" : null }, said.text) : h("p", { class: "muted none-said" }, "파일에 요청 문장이 없습니다.")),
    h("dl", { class: "inbox-facts" },
      h("dt", null, "가정한 값"), h("dd", null, s.assumed ? [h("b", { class: "num" }, `${s.assumed}개`), " · 에이전트가 스스로 정했습니다"] : "적힌 것이 없습니다."),
      h("dt", null, "고친 때"), h("dd", null, when(s.modified_at)),
      h("dt", null, "파일"), h("dd", null, h("ul", { class: "mono" }, place(s))),
      copies.length ? [h("dt", null, "다른 사본"), h("dd", null, copies.length > 3
        ? h("details", { class: "more", "data-k": "inbox-copies" }, h("summary", null, `${copies.length}곳`), h("ul", { class: "mono" }, copies.map(place)))
        : h("ul", { class: "mono" }, copies.map(place)))] : null),
    s.command ? h("div", { class: "inbox-do" },
      h("h4", null, "확인하는 방법"),
      h("p", null, h("b", null, s.root), " 폴더의 터미널에서 ", h("code", null, "<이름>"), "을 본인 이름으로 바꿔 실행하면 조건이 모두 나옵니다. 맞으면 끝에 ",
        h("code", null, "--yes"), "를 붙여 한 번 더 실행합니다."),
      h("div", { class: "cmdrow" }, h("code", { class: "cmd" }, s.command.split(/(<[^>]*>)/).map(t => t.startsWith("<") ? h("span", { class: "who" }, t) : t)), copyButton(s.command))) : null];
}

// ---- the list ----
function inboxRow(s, { member = false } = {}) {
  const said = inboxSaid(s).text;
  return h("li", null, h("button", { type: "button", class: "inbox-row" + (member ? " member" : ""), "data-key": inboxKey(s), tabindex: "-1" },
    h("span", { class: "t" }, member ? said || h("span", { class: "muted" }, "요청 문장 없음") : s.name, sceneMark(s.state)),
    h("span", { class: "at num" }, when(s.modified_at)),
    h("span", { class: "d" }, member ? h("span", { class: "mono" }, s.path.split("/").slice(-2).join("/")) : said || inboxFile(s.path)),
    h("span", { class: "as num" }, s.assumed ? `가정 ${s.assumed}` : null)));
}
function inboxGroupRow(g, open) {
  const odd = ["stale", "unknown"].map(st => [st, g.items.filter(s => s.state === st).length]).filter(([, n]) => n);
  return h("li", null, h("button", { type: "button", class: "inbox-row group", "data-group": g.name, "aria-expanded": String(open), tabindex: "-1" },
    h("span", { class: "t" }, g.name, odd.map(([st, n]) => sceneMark(st, n))),
    h("span", { class: "at num" }, when(g.items[0].modified_at)),
    h("span", { class: "d" }, inboxSaid(g.items[0]).text || inboxFile(g.items[0].path)),
    h("span", { class: "as inbox-n num" }, `${g.items.length}건`, glyph(open ? "up" : "down"))),
  open ? h("ul", null, g.items.map(s => inboxRow(s, { member: true }))) : null);
}
const inboxWide = () => INBOX.el.detail.getClientRects().length > 0;
const inboxRows = () => [...INBOX.el.list.querySelectorAll(".inbox-row")];
const inboxSelected = () => pendingScenes().find(s => inboxKey(s) === INBOX.key) || null;
// The filters in force: a remembered folder that no longer holds a scene hides nothing.
function inboxFilter(scenes) {
  const known = INBOX.folder === "all" || scenes.some(s => inboxPlaces(s).some(p => inboxFolder(p) === INBOX.folder));
  return { q: INBOX.q, state: INBOX.state in SCENE_STATE ? INBOX.state : "all", folder: known ? INBOX.folder : "all" };
}
function drawInboxList() {
  const { list, detail, sum, split } = INBOX.el;
  const scenes = pendingScenes(), f = inboxFilter(scenes), shown = scenes.filter(s => inboxMatch(s, f)), groups = inboxGroups(shown);
  const filtered = f.q || f.state !== "all" || f.folder !== "all";
  fill(sum, filtered ? [h("span", { class: "num" }, `${shown.length}건만 보입니다`), btn("필터 지우기", clearInbox, { quiet: true, icon: "close" })] : null);
  split.classList.toggle("none", !shown.length);
  if (!groups.some(g => g.items.some(s => inboxKey(s) === INBOX.key))) INBOX.key = groups.length ? inboxKey(groups[0].items[0]) : null;
  const had = list.contains(document.activeElement) ? document.activeElement.closest(".inbox-row") : null;
  const was = had && { ...had.dataset };
  fill(list, groups.length ? groups.map(g => g.items.length === 1 ? inboxRow(g.items[0]) : inboxGroupRow(g, !!f.q || INBOX.open.has(g.name)))
    : h("li", null, emptyState("찾는 장면이 없습니다", "검색어를 줄이거나 필터를 지우면 다시 나옵니다.")));
  markInbox();
  if (was) {
    const rows = inboxRows(), now = rows.find(r => was.key ? r.dataset.key === was.key : r.dataset.group === was.group) || rows.find(r => r.tabIndex === 0);
    if (now) { inboxStop(now); now.focus({ preventScroll: true }); }
  }
  const s = inboxSelected(), sig = JSON.stringify(s);
  if (sig !== INBOX.drawn.detail) { INBOX.drawn.detail = sig; fill(detail, s ? sceneDetail(s) : null); }
}
function inboxStop(row) { for (const r of inboxRows()) r.tabIndex = r === row ? 0 : -1; }  // one tab stop in the list
// The chosen scene's row, or its group's while the group is closed.
function markInbox() {
  const s = inboxSelected(), rows = inboxRows();
  const on = s && (rows.find(r => r.dataset.key === INBOX.key) || rows.find(r => r.dataset.group === s.name));
  for (const r of rows) r === on ? r.setAttribute("aria-current", "true") : r.removeAttribute("aria-current");
  inboxStop(on || rows[0]);
}
function chooseScene(key) {
  INBOX.key = key;
  markInbox();
  const s = inboxSelected(), sig = JSON.stringify(s);
  if (sig !== INBOX.drawn.detail) { INBOX.drawn.detail = sig; fill(INBOX.el.detail, s ? sceneDetail(s) : null); }
}
// A closed group stands for its newest scene.
const inboxNewest = name => inboxKey(inboxGroups(pendingScenes().filter(s => s.name === name && inboxMatch(s, inboxFilter(pendingScenes()))))[0].items[0]);
function toggleInboxGroup(name, open) {
  open ? INBOX.open.add(name) : INBOX.open.delete(name);
  drawInboxList();
}
function clickInbox(e) {
  const row = e.target.closest(".inbox-row");
  if (!row) return;
  inboxStop(row);
  if (row.dataset.group) {
    const open = row.getAttribute("aria-expanded") !== "true";
    if (open && inboxWide()) chooseScene(inboxNewest(row.dataset.group));
    toggleInboxGroup(row.dataset.group, open);
    return;
  }
  chooseScene(row.dataset.key);
  if (!inboxWide()) { const s = inboxSelected(); openDrawer(s.name, sceneDetail(s, true)); }
}
function keyInbox(e) {
  const row = e.target.closest(".inbox-row");
  if (!row || e.altKey || e.ctrlKey || e.metaKey) return;
  const rows = inboxRows(), i = rows.indexOf(row), g = row.dataset.group;
  if (g && (e.key === "ArrowRight" || e.key === "ArrowLeft")) { e.preventDefault(); toggleInboxGroup(g, e.key === "ArrowRight"); return; }
  if (e.key === "ArrowLeft" && row.classList.contains("member")) {
    e.preventDefault();
    row.closest("ul").parentElement.querySelector(".inbox-row").focus();
    return;
  }
  const j = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: rows.length - 1 }[e.key];
  if (j === undefined) return;
  e.preventDefault();
  if (rows[j]) moveInbox(rows[j]);
}
function moveInbox(row) {
  if (inboxWide()) chooseScene(row.dataset.key || inboxNewest(row.dataset.group));
  inboxStop(row);
  row.focus();
}

// ---- filters ----
function setInbox(k, v) {
  INBOX[k] = v;
  if (k !== "q") setPref("inbox." + k, v);
  drawInboxList();
}
function resetInbox() {
  INBOX.el.search.querySelector("input").value = "";
  INBOX.q = "";
  for (const k of ["state", "folder"]) { INBOX[k] = "all"; setPref("inbox." + k, "all"); }
  drawInboxFilters(pendingScenes());
}
function clearInbox() {
  resetInbox();
  drawInboxList();
  INBOX.el.search.querySelector("input").focus();
}
// For the command palette, which shows this view first: the waiting scene "<root>/<path>", its
// group opened, filters that hide it cleared. False when no such scene waits any more.
function inboxOpen(id) {
  const scenes = pendingScenes(), s = scenes.find(x => inboxKey(x) === id);
  if (!s || !INBOX.el) return false;
  if (!inboxMatch(s, inboxFilter(scenes))) resetInbox();
  INBOX.open.add(s.name);
  INBOX.key = id;
  drawInboxList();
  const row = inboxRows().find(r => r.dataset.key === id);
  row.scrollIntoView({ block: "center" });
  row.focus({ preventScroll: true });
  if (!inboxWide()) openDrawer(s.name, sceneDetail(s, true));
  return true;
}
function drawInboxFilters(scenes) {
  const { states, folder } = INBOX.el, f = inboxFilter(scenes);
  const n = st => scenes.filter(s => s.state === st).length;
  const focus = states.contains(document.activeElement);
  fill(states, segmented("확인 상태", [["all", "전체"], ...Object.entries(SCENE_STATE)], f.state, v => setInbox("state", v)));
  for (const b of states.querySelectorAll("button")) if (b.dataset.v !== "all") add(b, [h("span", { class: "num" }, ` ${n(b.dataset.v)}`)]);
  if (focus) states.querySelector('[aria-checked="true"]').focus();
  const counts = new Map();
  for (const s of scenes) for (const d of new Set(inboxPlaces(s).map(inboxFolder))) counts.set(d, (counts.get(d) || 0) + 1);
  const oneRoot = new Set([...counts.keys()].map(d => d.split("/")[0])).size < 2;
  fill(folder, h("option", { value: "all" }, "모든 폴더"), [...counts].sort(([a], [b]) => a.localeCompare(b)).map(([d, c]) =>
    h("option", { value: d }, `${oneRoot ? d.slice(d.indexOf("/") + 1) : d} (${c})`)));
  folder.value = f.folder;
}

// ---- the two parts ----
function buildInboxScenes() {
  const el = INBOX.el = {
    n: h("span", { class: "muted num" }), quiet: h("div"), states: h("div", { class: "inbox-states" }), sum: h("div", { class: "inbox-sum", role: "status" }),
    search: searchBox("이름, 요청, 파일 검색", "", v => setInbox("q", v)),
    folder: h("select", { class: "inbox-folder", "aria-label": "폴더", onchange: e => setInbox("folder", e.target.value) }),
    list: h("ul", { class: "inbox-list", "aria-label": "확인할 장면", onclick: clickInbox, onkeydown: keyInbox }),
    detail: h("div", { class: "inbox-detail", role: "region", "aria-label": "고른 장면" }),
  };
  el.search.addEventListener("keydown", e => {
    if (e.key === "ArrowDown" && inboxRows().length) { e.preventDefault(); moveInbox(inboxRows()[0]); }
  });
  el.split = h("div", { class: "inbox-split" },
    h("div", null, el.list, h("p", { class: "inbox-keys" }, h("kbd", null, "↑"), h("kbd", null, "↓"), h("span", null, "이동"), h("kbd", null, "c"), h("span", null, "명령 복사"))), el.detail);
  el.box = h("section", { class: "card inbox-scenes", "aria-label": "조건 확인" },
    h("div", { class: "inbox-head" }, h("h2", null, "조건 확인", el.n), el.sum),
    h("p", { class: "inbox-lead" }, "에이전트가 요청을 읽고 하중, 고정, 형상을 적은 장면입니다. 조건이 틀려도 계산은 끝까지 돌기 때문에 사람이 먼저 확인해야 합니다."),
    el.quiet, h("div", { class: "toolbar" }, el.search, el.states, el.folder), el.split);
}
function sceneBlock(scenes) {
  if (!INBOX.el) buildInboxScenes();
  const { box, n, quiet: q } = INBOX.el, sig = JSON.stringify([scenes, FAILED.scenes]);
  if (sig === INBOX.drawn.scenes) return box;
  INBOX.drawn.scenes = sig;
  box.hidden = !scenes.length && !FAILED.scenes;
  box.classList.toggle("bare", !scenes.length);
  fill(n, scenes.length ? `${scenes.length}건` : null);
  fill(q, quiet("scenes"));
  drawInboxFilters(scenes);
  drawInboxList();
  return box;
}
function askItem(d) {
  const href = safeHref(d.link);
  return h("li", null,
    h("div", { class: "ask" }, h("h3", null, d.title), d.detail ? h("p", { class: "d" }, d.detail) : null),
    d.options && d.options.length ? h("ol", { class: "opts", "aria-label": "선택지" }, d.options.map((o, i) => h("li", null, h("span", { class: "k num", "aria-hidden": "true" }, String(i + 1)), o))) : null,
    h("div", { class: "since" }, d.since ? h("span", null, when(d.since), "부터 기다립니다") : null,
      href ? h("a", { class: "go", href, target: "_blank", rel: "noopener noreferrer" }, "자세히 보기 ↗") : null));
}
function drawAsks(el, scenes) {
  const st = D.state, items = st && st.data ? st.data.decisions_pending || [] : null;
  const sig = JSON.stringify([items, st && st.errors, FAILED.state, !scenes.length]);
  if (sig === INBOX.drawn.asks) return;
  INBOX.drawn.asks = sig;
  if (!items) {
    fill(el, h("h2", null, "질문"), quiet("state") ||
      h("p", { class: "quiet" }, "진행 기록을 읽지 못해 기다리는 질문을 알 수 없습니다" + (st && st.errors && st.errors.length ? ": " + st.errors.join("; ") : ".")));
  } else if (!items.length) {
    fill(el, quiet("state"), scenes.length || FAILED.scenes ? h("p", { class: "inbox-noask" }, h("b", null, "답할 질문이 없습니다."), " 아래 조건만 확인하면 됩니다.")
      : h("div", { class: "none" }, h("div", { class: "word" }, "없음"), h("p", null, "기다리는 질문도, 확인할 조건도 없습니다.")));
  } else {
    fill(el, h("h2", null, "질문", h("span", { class: "muted num" }, `${items.length}건`)), quiet("state"),
      h("p", { class: "inbox-lead" }, "답은 작업을 맡긴 에이전트에게 알려 주세요. 이 화면에서는 고를 수 없습니다."),
      h("ol", { class: "dlist" }, items.map(askItem)));
  }
}
function renderDecisions() {
  const el = $("decide"), scenes = pendingScenes();
  if (!INBOX.asks || !el.contains(INBOX.asks)) {
    INBOX.asks = h("section", { class: "card inbox-asks", "aria-label": "질문" });
    INBOX.drawn = {};
    fill(el, INBOX.asks, sceneBlock(scenes));
  }
  drawAsks(INBOX.asks, scenes);
  sceneBlock(scenes);
}

command({ id: "inbox.copy", label: "확인 명령 복사", view: "inbox", key: "c", run: () => {
  const b = document.querySelector("#drawer[open] .copy") || document.querySelector("#decide .copy");
  if (b) b.click();
} });
command({ id: "inbox.search", label: "장면 검색", view: "inbox", key: "/", run: () => { if (INBOX.el) INBOX.el.search.querySelector("input").focus(); } });
