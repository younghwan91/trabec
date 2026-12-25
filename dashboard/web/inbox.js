// trabec research dashboard: 내가 정할 것: pending decisions and scenes that wait for a person.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- 내가 정할 것 --------------------------------------------------------------------------------
// The view only reads. A question is answered in the agent's own session (the page copies the answer's
// words, it sends nothing), and a scene an agent
// wrote (/api/scenes) is confirmed by the CLI command shown with it.
// Everything is built once: a refresh redraws a part only when what it shows has changed, so the
// reader keeps the focus, the typed search, the open groups and the chosen scene.
const SCENE_STATE = { unconfirmed: "아직 확인 안 함", stale: "확인과 다름", unknown: "알 수 없음" };
const INBOX = {
  q: "", state: pref("inbox.state", "all"), folder: pref("inbox.folder", "all"),
  open: new Set(), key: null, drawn: {}, el: null,
};
// Every scene no valid confirmation stands for. Those in the folder of a run that is over are inputs of the
// past: listed last, in a group of their own, and counted nowhere as waiting.
const openScenes = () => ((D.scenes && D.scenes.scenes) || []).filter(s => s && s.needs_confirmation);
const pendingScenes = () => openScenes().filter(s => !s.of_ended_run);

// ---- scenes: pure helpers (tests/dashboard/test_inbox_js.py) ----
const inboxKey = s => s.root + "/" + s.path;
const inboxFile = path => path.slice(path.lastIndexOf("/") + 1);
const inboxFolder = p => (p.root + "/" + p.path).replace(/\/[^/]*$/, "");
const inboxPlaces = s => [{ root: s.root, path: s.path }, ...(s.also_in || [])];
function inboxSaid(s) {  // an edit's request is recorded as "edit: ..."
  if (!s.said) return { label: "요청", text: null };
  const edit = /^edit:\s*/i.exec(s.said);
  return { label: edit ? "수정 요청" : "요청", text: s.said.slice(edit ? edit[0].length : 0) + (s.said_cut ? "… (뒤는 파일에 있습니다)" : "") };
}
// Why the scene stands here. Which file was written after the confirmation is known, by its file time; what
// changed in it, or who did it, is not.
const SCENE_FILE = { scene: "장면 파일", shape: "형상 파일", missing: "형상 파일" };
function sceneNote(s, time) {
  const past = s.of_ended_run ? ["끝난 실행의 폴더에 있는 입력이라 정할 것으로 세지 않습니다."] : [];
  if (s.state === "unconfirmed") return ["아직 아무도 확인하지 않았습니다.", ...past];
  if (s.state === "unknown") return ["확인 기록은 있지만 지금 파일과 맞는지 이 화면에서는 알 수 없습니다.", ...(past.length ? past : ["아래 명령을 실행해 확인하세요."])];
  if (s.state !== "stale") return [s.state];
  const files = (s.written_after || []).map(f => `${SCENE_FILE[f.kind]} ${f.file}(${f.at ? time(f.at) : "지금은 없음"})`);
  return ["지금 파일과 확인 기록이 맞지 않습니다.", files.length ? `확인한 뒤에 쓰인 파일: ${files.join(", ")}.` : "어느 파일이 달라졌는지는 파일 시각만으로 알 수 없습니다.",
    ...(past.length ? past : ["다시 확인해야 합니다."])];
}
// Who confirmed it and when, as the file says, and that it does not hold any more.
function sceneConfirmed(s, time) {
  const c = s.confirmation_says;
  return c && [c.by || "이름 없음", c.at ? time(c.at) : "시각 없음", s.state === "stale" ? "더 이상 유효하지 않습니다" : "지금도 유효한지 알 수 없습니다"].join(" · ");
}
// What the agent assumed: the count opens to its lines, as the file has them. The engine's own notes stand in the
// same place of the file, but nobody has to judge them: they are named apart, once.
function assumedLeft(s) {  // what the lines below the count do not show, or null
  const left = s.assumed - (s.assumed_lines || []).length;
  return [left ? `${left}개는 여기에 다 담지 못했습니다.` : null, s.assumed_cut ? `“…”로 끝나는 긴 줄 ${s.assumed_cut}개는 뒤를 줄였습니다.` : null,
    left || s.assumed_cut ? "전체는 파일에 있습니다." : null].filter(Boolean).join(" ") || null;
}
const engineNotes = s => s.engine_notes ? `엔진이 적은 메모 ${s.engine_notes}개는 세지 않았습니다.${s.engine_warnings ? ` 그중 ${s.engine_warnings}개는 경고입니다.` : ""}` : null;
function inboxMatch(s, { q, state, folder }) {
  if (state !== "all" && s.state !== state) return false;
  if (folder !== "all" && !inboxPlaces(s).some(p => inboxFolder(p) === folder)) return false;
  const text = [s.name, s.said, ...inboxPlaces(s).map(p => p.root + "/" + p.path)].join("\n").toLowerCase();
  return q.toLowerCase().split(/\s+/).every(w => text.includes(w));
}
// One group per problem name. A scene that no longer matches its confirmation comes
// first, its group with it: someone may still rely on that confirmation. Then the newest. `at` is the
// group's newest time.
function inboxGroups(scenes) {
  const at = s => Date.parse(s.modified_at) || 0, late = s => s.state === "stale" ? 0 : 1;
  const by = new Map();
  for (const s of [...scenes].sort((a, b) => late(a) - late(b) || at(b) - at(a) || inboxKey(a).localeCompare(inboxKey(b)))) {
    if (!by.has(s.name)) by.set(s.name, []);
    by.get(s.name).push(s);
  }
  return [...by].map(([name, items]) => ({ name, items, at: items.reduce((a, s) => at(s) > at(a) ? s : a).modified_at }));
}
// The list from top to bottom: the groups that wait, then the inputs of runs that are over.
const inboxGroupOf = s => (s.of_ended_run ? "past:" : "") + s.name;  // one name can stand in both parts
const inboxParts = scenes => [false, true].map(past => inboxGroups(scenes.filter(s => !!s.of_ended_run === past)).map(g => ({ ...g, id: inboxGroupOf(g.items[0]) })));
// A question written without its title is still a question: it is called by its id and shown with what it has.
const askTitle = d => d.title || `제목 없는 질문 “${d.id}”`;
// What [답 복사] puts on the clipboard: the agent gets the question with the answer, so it can be
// pasted into any session.
const inboxAnswer = (d, option) => `질문: ${askTitle(d)}${d.id ? ` (${d.id})` : ""}\n답: ${option}`;

// Which question an answer was copied for: its id and a hash of its words (FNV-1a), so a question that
// was changed starts fresh.
function inboxAskKey(d) {
  let n = 0x811c9dc5;
  for (const c of JSON.stringify([d.title, d.detail || "", d.options || []])) n = Math.imul(n ^ c.codePointAt(0), 0x01000193) >>> 0;
  return `${d.id ?? ""}:${n.toString(36)}`;
}
// The marks with `d` answered by `option` at `at`; those of questions that no longer wait are dropped.
function inboxMarked(marks, items, d, option, at) {
  const live = new Set(items.map(inboxAskKey));
  return { ...Object.fromEntries(Object.entries(marks).filter(([k]) => live.has(k))), [inboxAskKey(d)]: { option, at } };
}

// ---- copy ----
// The copied answers, in this browser only. They say what the reader did, never that a question is answered:
// it waits, and counts, until the record changes. In memory too, for a browser that stores nothing.
let INBOX_COPIED = null;
function inboxCopied(d) {
  if (!INBOX_COPIED) { const v = pref("inbox.copied", {}); INBOX_COPIED = v && typeof v === "object" ? v : {}; }
  const m = INBOX_COPIED[inboxAskKey(d)];
  return m && typeof m.option === "string" ? m : null;
}
function inboxMark(d, option) {
  inboxCopied(d);  // read once
  INBOX_COPIED = inboxMarked(INBOX_COPIED, (D.state && D.state.data && D.state.data.decisions_pending) || [], d, option, new Date().toISOString());
  setPref("inbox.copied", INBOX_COPIED);
  renderHealth();  // 개요 names the copied answer in the question's row
}
function inboxCopiedNote(d) {
  const m = inboxCopied(d);
  return m && [h("p", null, glyph("check"), h("span", null, h("b", null, "답을 복사했습니다"), ` · ${m.option} · `, when(m.at))),
    h("p", { class: "muted" }, "에이전트에 붙여 넣으세요. 답이 기록되면 이 질문은 사라집니다.")];
}
// The text to the clipboard; the button says what it copies and, for a moment, that it did. Without a
// clipboard (an http page, an old browser) the text in source() is selected instead, for Ctrl+C.
function inboxCopy(text, label, attrs, source, done) {
  const face = word => [glyph(word === "복사했습니다" ? "check" : "copy"), word];
  const b = h("button", { type: "button", ...attrs }, face(label));
  b.addEventListener("click", async () => {
    let ok = false;
    try { if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); ok = true; } }
    catch (e) { ok = false; }
    if (ok) { if (done) done(); } else {
      const code = source(b);
      if (code) { const r = document.createRange(); r.selectNodeContents(code); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r); }
    }
    if (!ok) said("복사할 글을 선택해 두었습니다. Ctrl+C를 누르세요.");
    fill(b, face(ok ? "복사했습니다" : "Ctrl+C를 누르세요"));
    setTimeout(() => fill(b, face(label)), 2500);
  });
  return b;
}
// The confirm command. Its <이름> placeholder stays: the person who confirms types their own name
// (--by), which no page fills in for them.
const copyButton = (text, attrs) => inboxCopy(text, "복사", { class: "btn copy", "aria-label": "명령 복사", ...attrs }, b => b.parentElement && b.parentElement.querySelector("code"), () => said("명령을 복사했습니다."));

// ---- one scene ----
// The request, whole. A long one shows its first lines and folds the rest away behind one tap; how long it is
// is known only once it has a width, so the box is watched (the drawer, a turned phone).
const SAID_LINES = 6;  // = .inbox-said .fold
const inboxLong = (height, line) => height / line > SAID_LINES + 2;  // never a tap for two lines
function inboxRequest(text) {
  const p = h("p", { class: text.length > 90 ? "long" : null }, unparted(text.replace(/\n\s*\n/g, "\n")));  // no empty line: the fold could end on it
  const b = btn("요청 끝까지 보기", () => { open = !open; fit(); if (!open) p.scrollIntoView({ block: "nearest" }); }, { quiet: true, "data-f": "rest" });
  let open = false;
  b.classList.add("inbox-rest");
  function fit() {
    if (!p.clientHeight) return;
    const long = inboxLong(p.scrollHeight, parseFloat(getComputedStyle(p).lineHeight));
    p.classList.toggle("fold", long && !open);
    b.hidden = !long;
    b.setAttribute("aria-expanded", String(open));
    fill(b, open ? "접기" : "요청 끝까지 보기", chevron("down"));
  }
  b.hidden = true;
  new ResizeObserver(fit).observe(p);
  return [p, b];
}
function sceneAssumed(s) {
  const key = "inbox-assumed", left = assumedLeft(s), notes = engineNotes(s);
  const d = s.assumed ? h("details", { class: "more", "data-k": key }, h("summary", { "data-f": "assumed" }, h("span", null, h("b", { class: "num" }, `${s.assumed}개`), " · 에이전트가 스스로 정했습니다")),
    h("ul", null, (s.assumed_lines || []).map(t => h("li", null, unparted(t)))), left ? h("p", { class: "muted" }, left) : null) : h("p", null, "에이전트가 가정했다고 적은 값이 없습니다.");
  if (s.assumed) d.open = OPEN.has(key);
  return [d, notes ? h("p", { class: "muted" }, notes) : null];
}
const sceneMark = (state, n, all) => state === "unconfirmed" && !all ? null : mark((SCENE_STATE[state] || state) + (n > 1 ? ` ${n}` : ""), "warn", { small: true });
function sceneDetail(s, inDrawer) {
  const said = inboxSaid(s), copies = s.also_in || [];
  const place = p => h("li", null, h("span", { class: "muted" }, p.root + "/"), p.path);
  return [
    h("div", { class: "inbox-who" }, inDrawer ? null : h("h3", null, s.name), s.of_ended_run ? sceneMark(s.state, 0, true) : [h("span", { class: "vbadge need" }, "확인 필요"), sceneMark(s.state)]),
    h("p", { class: "inbox-note" }, unparted(sceneNote(s, fullTime).join(" "))),
    h("div", { class: "inbox-said" }, h("span", { class: "muted" }, said.label),
      said.text ? inboxRequest(said.text) : h("p", { class: "muted unsaid" }, "파일에 요청 문장이 없습니다.")),
    h("dl", { class: "inbox-facts" },
      h("dt", null, "가정한 값"), h("dd", { class: "inbox-assumed" }, sceneAssumed(s)),
      s.confirmation_says ? [h("dt", null, "확인 기록"), h("dd", null, sceneConfirmed(s, fullTime))] : null,
      h("dt", null, "파일 시각"), h("dd", null, when(s.modified_at)),
      h("dt", null, "파일"), h("dd", null, h("ul", { class: "mono" }, place(s))),
      copies.length ? [h("dt", null, "다른 사본"), h("dd", null, copies.length > 3
        ? h("details", { class: "more", "data-k": "inbox-copies" }, h("summary", { "data-f": "copies" }, `${copies.length}곳`), h("ul", { class: "mono" }, copies.map(place)))
        : h("ul", { class: "mono" }, copies.map(place)))] : null),
    s.command ? h("div", { class: "inbox-do" },
      h(inDrawer ? "h3" : "h4", null, "확인하는 방법"),
      h("p", null, h("b", null, s.root), " 폴더의 터미널에서 ", h("code", null, "<이름>"), "을 본인 이름으로 바꿔 실행하면 조건이 모두 나옵니다. 맞으면 끝에 ",
        h("code", null, "--yes"), "를 붙여 한 번 더 실행하세요."),
      h("div", { class: "inbox-cmd" }, h("code", { class: "cmd" }, s.command.split(/(<[^>]*>)/).map(t => t.startsWith("<") ? h("span", { class: "who" }, t) : t)), copyButton(s.command, { "data-f": "copy:" + inboxKey(s), title: inDrawer ? null : "명령 복사 (c)" }))) : null];
}

// ---- the list ----
function inboxRow(s, { member = false } = {}) {
  const said = inboxSaid(s).text;
  return h("li", null, h("button", { type: "button", class: "inbox-row opens" + (member ? " member" : ""), "data-key": inboxKey(s), "data-f": "scene:" + inboxKey(s), tabindex: "-1" },
    h("span", { class: "t" }, member ? said || h("span", { class: "muted" }, "요청 문장 없음") : s.name, sceneMark(s.state)),
    h("span", { class: "at num" }, when(s.modified_at)),
    h("span", { class: "d", title: member ? s.path : said }, member ? h("span", { class: "mono" }, s.path.split("/").slice(-2).join("/")) : said || inboxFile(s.path)),
    h("span", { class: "as num" }, s.assumed ? `가정 ${s.assumed}` : null)));
}
function inboxGroupRow(g, open) {
  const odd = ["stale", "unknown"].map(st => [st, g.items.filter(s => s.state === st).length]).filter(([, n]) => n);
  return h("li", null, h("button", { type: "button", class: "inbox-row opens group", "data-group": g.id, "data-f": "group:" + g.id, "aria-expanded": String(open), tabindex: "-1" },
    h("span", { class: "t" }, g.name, odd.map(([st, n]) => sceneMark(st, n))),
    h("span", { class: "at num" }, when(g.at)),
    h("span", { class: "d", title: inboxSaid(g.items[0]).text }, inboxSaid(g.items[0]).text || inboxFile(g.items[0].path)),
    h("span", { class: "as inbox-n num" }, `${g.items.length}건`, chevron("down"))),
  open ? h("ul", null, g.items.map(s => inboxRow(s, { member: true }))) : null);
}
const inboxWide = () => INBOX.el.detail.getClientRects().length > 0;
const inboxRows = () => [...INBOX.el.list.querySelectorAll(".inbox-row")];
const inboxSelected = () => openScenes().find(s => inboxKey(s) === INBOX.key) || null;
// The filters in force: a remembered folder that no longer holds a scene hides nothing.
function inboxFilter(scenes) {
  if (scenes.length < 2) return { q: "", state: "all", folder: "all" };  // one scene has no tools, so nothing may hide it
  const known = INBOX.folder === "all" || scenes.some(s => inboxPlaces(s).some(p => inboxFolder(p) === INBOX.folder));
  return { q: INBOX.q, state: INBOX.state in SCENE_STATE ? INBOX.state : "all", folder: known ? INBOX.folder : "all" };
}
function drawInboxList() {
  const { list, detail, sum, split } = INBOX.el;
  const scenes = openScenes(), f = inboxFilter(scenes), shown = scenes.filter(s => inboxMatch(s, f)), [waits, past] = inboxParts(shown), groups = [...waits, ...past];
  const filtered = f.q || f.state !== "all" || f.folder !== "all";
  fill(sum, filtered ? [h("span", { class: "num" }, `${shown.length}건만 보입니다`), btn("필터 지우기", clearInbox, { quiet: true, icon: "close" })] : null);
  split.classList.toggle("no-rows", !shown.length);
  if (!groups.some(g => g.items.some(s => inboxKey(s) === INBOX.key))) INBOX.key = groups.length ? inboxKey(groups[0].items[0]) : null;
  const row = g => { const open = g.items.length > 1 && (!!f.q || INBOX.open.has(g.id));  // a group whose scenes are the same stays as it stands (runs.js)
    return { key: "g:" + g.id, sig: JSON.stringify([g.items, open]), build: () => g.items.length === 1 ? inboxRow(g.items[0]) : inboxGroupRow(g, open) }; };
  const ended = shown.filter(s => s.of_ended_run).length, head = { key: "past", sig: String(ended), build: () => h("li", { class: "inbox-past" }, "끝난 실행의 입력 ", h("span", { class: "num" }, `${ended}건`)) };
  keepFocus(list, () => { keptRows(list, groups.length ? [...waits.map(row), ...(past.length ? [head] : []), ...past.map(row)]
    : [{ key: "none", sig: "", build: () => h("li", null, emptyState("찾는 장면이 없습니다", "찾는 말을 줄이거나 필터를 지우면 다시 나옵니다.")) }]); markInbox(); });
  if (list.contains(document.activeElement)) inboxStop(document.activeElement);
  const s = inboxSelected(), sig = JSON.stringify(s);
  if (sig !== INBOX.drawn.detail) { INBOX.drawn.detail = sig; fill(detail, s ? sceneDetail(s) : null); }
}
// Where the reader is in the scenes: the chosen one's row, without rows the search, without scenes the questions.
function inboxHere() {
  if (INBOX.el.box.hidden) return document.querySelector("#decide :is([data-ask], .inbox-noask, .inbox-none, .inbox-yet)") || $("view-title");
  return inboxRows().find(r => r.tabIndex === 0) || (openScenes().length > 1 ? INBOX.el.search.querySelector("input") : $("view-title"));
}
function inboxStop(row) { for (const r of inboxRows()) r.tabIndex = r === row ? 0 : -1; }  // one tab stop in the list
// The chosen scene's row, or its group's while the group is closed.
function markInbox() {
  const s = inboxSelected(), rows = inboxRows();
  const on = s && (rows.find(r => r.dataset.key === INBOX.key) || rows.find(r => r.dataset.group === inboxGroupOf(s)));
  for (const r of rows) r === on ? r.setAttribute("aria-current", "true") : r.removeAttribute("aria-current");
  inboxStop(on || rows[0]);
}
function chooseScene(key) {
  INBOX.key = key;
  markInbox();
  const s = inboxSelected(), sig = JSON.stringify(s);
  if (sig !== INBOX.drawn.detail) { INBOX.drawn.detail = sig; fill(INBOX.el.detail, s ? sceneDetail(s) : null); }
}
// A closed group stands for its first scene.
const inboxFirst = id => inboxKey(inboxParts(openScenes().filter(s => inboxGroupOf(s) === id && inboxMatch(s, inboxFilter(openScenes())))).flat()[0].items[0]);
function toggleInboxGroup(id, open) {
  open ? INBOX.open.add(id) : INBOX.open.delete(id);
  drawInboxList();
}
function clickInbox(e) {
  const row = e.target.closest(".inbox-row");
  if (!row) return;
  inboxStop(row);
  if (row.dataset.group) {
    const open = row.getAttribute("aria-expanded") !== "true";
    if (open && inboxWide()) chooseScene(inboxFirst(row.dataset.group));
    toggleInboxGroup(row.dataset.group, open);
    return;
  }
  chooseScene(row.dataset.key);
  if (!inboxWide()) { const s = inboxSelected(); openInboxDrawer(s); }
}
// Closed, it gives the focus to the scene's row, or to the one in its place when the scene waits no more.
// (The X that closed it still has the focus then, when the row it came from was drawn anew.)
const openInboxDrawer = s => openDrawer(s.name, sceneDetail(s, true), () => { if ($("drawer").contains(document.activeElement)) document.activeElement.blur(); }, { focus: inboxHere });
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
  if (inboxWide()) chooseScene(row.dataset.key || inboxFirst(row.dataset.group));
  inboxStop(row);
  row.focus();
}

// ---- filters ----
function setInbox(k, v) {
  INBOX[k] = v;
  if (k !== "q") setPref("inbox." + k, v);
  drawInboxList();
  inboxSay();
}
function inboxSay() {  // what the reader's own search or filter left
  const all = openScenes(), f = inboxFilter(all), n = all.filter(s => inboxMatch(s, f)).length;
  said(!n ? "찾는 장면이 없습니다." : n < all.length ? `장면 ${all.length}건 중 ${n}건` : `장면 ${n}건 모두`);
}
function resetInbox() {
  INBOX.el.search.querySelector("input").value = "";
  INBOX.q = "";
  for (const k of ["state", "folder"]) { INBOX[k] = "all"; setPref("inbox." + k, "all"); }
  drawInboxFilters(openScenes());
}
function clearInbox() {
  resetInbox();
  drawInboxList();
  inboxSay();
  INBOX.el.search.querySelector("input").focus();
}
// For the command palette, which shows this view first: the waiting scene "<root>/<path>", its
// group opened, filters that hide it cleared. False when no such scene waits any more.
function inboxOpen(id) {
  const scenes = openScenes(), s = scenes.find(x => inboxKey(x) === id);
  if (!s || !INBOX.el) return false;
  if (!inboxMatch(s, inboxFilter(scenes))) resetInbox();
  INBOX.open.add(inboxGroupOf(s));
  INBOX.key = id;
  drawInboxList();
  const row = inboxRows().find(r => r.dataset.key === id);
  row.scrollIntoView({ block: "center" });
  row.focus({ preventScroll: true });
  if (!inboxWide()) openInboxDrawer(s);
  return true;
}
// For a row that names one thing here (the overview, the palette), after goTo("inbox"): the question
// `id`, or the scenes with the first of them chosen. The page moves only when it is not in the window yet;
// the line that says where an answer goes stays above the questions (sticky), so the edges are measured first (ui.js).
function inboxAsk(id) {
  const li = [...document.querySelectorAll("#decide [data-ask]")].find(x => x.dataset.ask === String(id));
  if (!li) return;
  overEdges();
  const at = li.getBoundingClientRect(), bar = $("tabs").getBoundingClientRect(), foot = bar.top > innerHeight / 2 ? innerHeight - bar.top : 0;  // the bar of views, when it lies below
  if (at.top < 0 || at.bottom > innerHeight - foot) li.scrollIntoView({ block: "start" });
  li.focus({ preventScroll: true });
}
function inboxScenes() {
  if (!INBOX.el || INBOX.el.box.hidden) return;
  const all = inboxParts(openScenes()).flat();
  if (all.length && !inboxMatch(all[0].items[0], inboxFilter(openScenes()))) resetInbox();
  INBOX.key = all.length ? inboxKey(all[0].items[0]) : null;
  drawInboxList();
  overEdges();
  INBOX.el.box.scrollIntoView({ block: "start" });
  const row = inboxRows().find(r => r.tabIndex === 0);
  if (row) row.focus({ preventScroll: true });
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
    n: h("span", { class: "muted num" }), quiet: h("div"), states: h("div", { class: "inbox-states" }), sum: h("div", { class: "inbox-sum" }),
    search: searchBox("이름, 요청, 파일로 찾기", "", v => setInbox("q", v), inboxRows),
    folder: h("select", { class: "inbox-folder", "aria-label": "폴더", onchange: e => setInbox("folder", e.target.value) }),
    list: h("ul", { class: "inbox-list", "aria-label": "확인할 장면", onclick: clickInbox, onkeydown: keyInbox }),
    detail: h("div", { class: "inbox-detail", role: "region", "aria-label": "고른 장면" }),
  };
  el.search.addEventListener("keydown", e => {
    if (e.key === "ArrowDown" && e.defaultPrevented) moveInbox(inboxRows()[0]);  // beside the list the first hit's conditions show, too
  });
  el.split = h("div", { class: "inbox-split" },
    h("div", null, el.list, h("p", { class: "inbox-keys" }, el.move = h("span", { class: "inbox-move" }, h("kbd", null, "↑"), h("kbd", null, "↓"), h("span", null, "이동")), h("kbd", null, "c"), h("span", null, "명령 복사"))), el.detail);
  el.box = h("section", { class: "inbox-scenes", "aria-label": "조건 확인" },
    h("div", { class: "inbox-head" }, h("h2", { class: "sec-title" }, "조건 확인 ", el.n), el.sum),
    h("p", { class: "inbox-lead" }, "에이전트가 요청을 읽고 하중, 지지, 형상을 적은 장면입니다. 조건이 틀려도 계산은 끝까지 돌기 때문에 사람이 먼저 확인해야 합니다."),
    el.quiet, el.tools = h("div", { class: "toolbar" }, el.search, el.states, el.folder), el.split);
}
function sceneBlock(scenes) {
  if (!INBOX.el) buildInboxScenes();
  const left = (D.scenes && D.scenes.warnings) || [];
  const { box, n, quiet: q } = INBOX.el, sig = JSON.stringify([scenes, quietKey("scenes"), left]);
  if (sig === INBOX.drawn.scenes) return box;
  INBOX.drawn.scenes = sig;
  box.hidden = !scenes.length && !!D.scenes && !left.length;
  box.classList.toggle("bare", !scenes.length);
  INBOX.el.tools.hidden = INBOX.el.move.hidden = scenes.length < 2;  // nothing to search, filter or walk through
  const waits = scenes.filter(s => !s.of_ended_run).length;
  fill(n, waits || left.length ? countWords(waits, waitsKnown().scenes) : null);
  if (left.length < 4 && !INBOX.told) OPEN.add("left:scenes");  // few enough to stand there named, until the reader folds them
  INBOX.told = INBOX.told || left.length > 0;
  fill(q, quiet("scenes"), leftOut("scenes", { says: "해 이 목록에서 뺐습니다. 확인할 장면일 수 있습니다." }));
  drawInboxFilters(scenes);
  drawInboxList();
  return box;
}
// One possible answer: words to read, and a button that copies them with the question.
function inboxOption(d, o, done, i) {
  const text = inboxAnswer(d, o), li = h("li", null, h("span", { class: "o" }, unparted(o)));
  const shown = () => {  // no clipboard: the text itself, to select
    let p = li.querySelector("code");
    if (!p) li.append(p = h("code", { class: "sunken", oncopy: done }, text));
    return p;
  };
  li.append(inboxCopy(text, "답 복사", { class: "btn", "data-f": `answer:${d.id}:${i}`, "aria-label": `${o}: 이 답 복사`, "aria-describedby": `ask-${d.id}`, title: "질문과 이 답을 복사합니다" }, shown, done));
  return li;
}
function askItem(d) {
  const href = safeHref(d.link), note = h("div", { class: "inbox-copied" }, inboxCopiedNote(d));
  const done = o => () => { inboxMark(d, o); fill(note, inboxCopiedNote(d)); said(`답을 복사했습니다: ${o}. 에이전트에 붙여 넣으세요.`); };
  return h("li", { "data-ask": d.id, "data-f": `ask:${d.id}`, tabindex: "-1" },
    h("div", null, h("h3", { class: "headline", id: `ask-${d.id}` }, unparted(askTitle(d))), d.detail ? h("p", { class: "d" }, unparted(d.detail)) : null,
      d.title ? null : h("p", { class: "d muted" }, "기록에 제목이 빠져 있습니다. 무엇을 정할지 에이전트에게 확인하세요.")),
    d.options && d.options.length ? h("div", { class: "inbox-ans" }, h("ul", { class: "inbox-opts", "aria-label": "답" }, d.options.map((o, i) => inboxOption(d, o, done(o), i))), note) : null,
    h("div", { class: "inbox-since" }, d.since ? h("span", null, when(d.since), "부터 기다립니다") : null,
      href ? h("a", { class: "go", "data-f": `more:${d.id}`, "aria-describedby": `ask-${d.id}`, href, target: "_blank", rel: "noopener noreferrer" }, "자세히 보기 ", h("span", { "aria-hidden": "true" }, "↗"), h("span", { class: "sr" }, "새 탭")) : null));
}
function drawAsks(el, scenes) {
  const st = D.state, items = st && st.data ? st.data.decisions_pending || [] : null, sure = waitsKnown();
  const bad = ((st && st.warnings) || []).filter(w => /^decisions_pending\[/.test(w)), dropped = bad.filter(w => / dropped: /.test(w)).length;
  const sig = JSON.stringify([items, st && st.errors, quietKey("state"), !scenes.length, sure, bad]);
  if (sig === INBOX.drawn.asks) return;
  INBOX.drawn.asks = sig;
  const part = dropped ? quietNote(`질문 ${dropped}건은 형식이 맞지 않아 읽지 못했습니다. 무엇을 물었는지 에이전트에게 확인하세요.`, { lost: true, title: bad.join("\n") }) : null;
  if (!items && stateMissing()) {
    fill(el, secTitle("질문"), h("div", { class: "empty inbox-yet", tabindex: "-1" }, h("b", null, "아직 진행 기록이 없습니다"),
      h("p", null, "작업을 맡은 에이전트가 정할 것을 이 기록에 적으면 여기에 나옵니다. 저절로 생기지는 않으니 에이전트에게 써 달라고 하세요."),
      h("p", { class: "why" }, "쓸 곳: ", h("span", { class: "mono" }, st.source), h("br"), "형식 예: ", h("span", { class: "mono" }, "dashboard/state.example.json"))));
  } else if (!items) {
    const gone = /not found/.test((st && st.errors || [])[0]);
    fill(el, secTitle("질문"), quiet("state") ||
      h("div", { class: "empty lost" }, h("b", null, gone ? "진행 기록 파일이 없어졌습니다" : "진행 기록을 읽지 못했습니다"), h("p", null, `기다리는 질문이 있는지 알 수 없습니다. ${RETRY_KO}`),
        st && st.errors && st.errors.length ? h("p", { class: "why" }, "받은 오류: " + st.errors.join("; ")) : null));
  } else if (!items.length) {
    const sureNone = !scenes.length && sure.scenes === "ok" && !dropped;
    fill(el, part, !sureNone ? (dropped ? null : h("p", { class: "inbox-noask", tabindex: "-1" }, h("b", null, "답할 질문이 없습니다."), scenes.length ? " 아래 조건만 확인하면 됩니다." : null))
      : h("div", { class: "inbox-none", tabindex: "-1" }, h("div", { class: "headline big" }, "없음"), h("p", null, "기다리는 질문도, 확인할 조건도 없습니다.")));
  } else {
    fill(el, secTitle("질문", countWords(items.length, sure.asks)), part,
      h("p", { class: "inbox-lead" }, "답은 작업을 맡긴 에이전트에게 알려 주세요. [답 복사]를 누르면 질문과 답이 함께 복사됩니다."),
      h("ol", { class: "inbox-qs" }, items.map(askItem)));
  }
}
// The poll takes away what was answered or confirmed elsewhere. A control that goes with it leaves the focus on
// the question in its place (then the last one, then the words that none is left), or on the scenes' list: never
// on another scene's copy button, which looks the same.
function renderDecisions() {
  const el = $("decide"), scenes = openScenes(), at = document.activeElement;
  const li = at && at.closest("[data-ask]"), i = li ? [...li.parentElement.children].indexOf(li) : INBOX.asks && INBOX.asks.contains(at) ? 0 : -1;
  keepFocus(el, () => {
    if (!INBOX.asks || !el.contains(INBOX.asks)) {
      INBOX.asks = h("section", { class: "inbox-asks", "aria-label": "질문" });
      INBOX.drawn = {};
      fill(el, INBOX.asks, sceneBlock(scenes));
    }
    drawAsks(INBOX.asks, scenes.filter(s => !s.of_ended_run));
    sceneBlock(scenes);
  }, () => {
    if (i < 0) return inboxHere();
    const all = INBOX.asks.querySelectorAll("[data-ask]");
    return all[Math.min(i, all.length - 1)] || INBOX.asks.querySelector("[tabindex]") || inboxHere();
  });
}

command({ id: "inbox.copy", label: "확인 명령 복사", view: "inbox", key: "c", run: () => {
  const b = document.querySelector("#decide .copy");
  if (b) b.click();
} });
command({ id: "inbox.search", label: "장면 찾기", view: "inbox", key: "/", run: () => { if (INBOX.el && !INBOX.el.tools.hidden) INBOX.el.search.querySelector("input").focus(); } });
command({ id: "inbox.move", label: "이전, 다음 장면", view: "inbox", key: ["ArrowUp", "ArrowDown"] });  // keyInbox reads these
command({ id: "inbox.group", label: "장면 묶음 접기, 펼치기", view: "inbox", key: ["ArrowLeft", "ArrowRight"] });
