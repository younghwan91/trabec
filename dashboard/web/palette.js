// trabec research dashboard: the command palette (Ctrl+K), the keyboard shortcuts and their list ("?").
// A classic script of the page, loaded after shell.js; it shares app.js's helpers and state.
"use strict";

// ---- matching ------------------------------------------------------------------------------------
// Names are compared as the keys that type them, so a word matches while it is still being typed:
// "실해" and even "싫" (실 + the ㅎ of 행) are on the way to "실행". A run of consonants alone also
// matches first letters: "ㅅㅎ" is 실행.
const PAL_CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ", PAL_JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ";
const PAL_JONG = ["", ..."ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"];
const PAL_PAIR = { ㄳ: "ㄱㅅ", ㄵ: "ㄴㅈ", ㄶ: "ㄴㅎ", ㄺ: "ㄹㄱ", ㄻ: "ㄹㅁ", ㄼ: "ㄹㅂ", ㄽ: "ㄹㅅ", ㄾ: "ㄹㅌ", ㄿ: "ㄹㅍ", ㅀ: "ㄹㅎ", ㅄ: "ㅂㅅ",
  ㅘ: "ㅗㅏ", ㅙ: "ㅗㅐ", ㅚ: "ㅗㅣ", ㅝ: "ㅜㅓ", ㅞ: "ㅜㅔ", ㅟ: "ㅜㅣ", ㅢ: "ㅡㅣ" };
// -> {keys: the key strokes, at: where each character starts in them, first: each character's first key}
const PAL_SEEN = new Map();  // text -> its keys: every letter typed asks for the same names again
function palKeys(text) {
  if (!PAL_SEEN.has(text)) PAL_SEEN.set(text, palSpell(text));
  return PAL_SEEN.get(text);
}
function palSpell(text) {
  const out = { keys: "", at: [], first: "" };
  for (const ch of String(text).normalize("NFC").toLowerCase()) {
    const c = ch.charCodeAt(0) - 0xac00;
    const parts = c >= 0 && c < 11172 ? [PAL_CHO[Math.floor(c / 588)], PAL_JUNG[Math.floor(c / 28) % 21], PAL_JONG[c % 28]] : [ch];
    out.at.push(out.keys.length);
    out.first += parts[0];
    out.keys += parts.map(p => PAL_PAIR[p] || p).join("");
  }
  return out;
}
// How well one typed word fits a text: 0 not at all, more is better. In order: from the start, from
// a word's start, inside a word, first letters, then letters in order from a word's start (dfr: drone_frame).
function palScore(word, text) {
  const q = palKeys(word).keys, t = palKeys(text);
  if (!q) return 1;
  const starts = i => i === 0 || /[\s_\-/.·(]/.test(t.first[i - 1]);
  let best = 0;
  for (let i = 0; i < t.at.length; i++)
    if (t.keys.startsWith(q, t.at[i])) best = Math.max(best, i === 0 ? 100 : starts(i) ? 80 : 50);
  if (best) return best;
  if (/^[ㄱ-ㅎ]+$/.test(q)) { const i = t.first.indexOf(q); return i < 0 ? 0 : starts(i) ? 60 : 30; }
  if (!/^[a-z0-9]{2,}$/.test(q)) return 0;
  for (let s = 0; s < t.first.length; s++) {
    if (!starts(s) || t.first[s] !== q[0]) continue;
    let i = s, n = 1;
    while (n < q.length && ++i < t.first.length) if (t.first[i] === q[n]) n++;
    if (n === q.length && i - s < q.length * 4) return 20;
  }
  return 0;
}
// Every word of the query must fit the entry's label, its other names or its detail; or the entry itself says that the
// whole query is in what it stands for (`says`: a run's record).
const PAL_OWN = 15;  // a word that stands only in the record: after every name that fits
function palRank(query, entries, recent = []) {
  const words = query.trim().split(/\s+/).filter(Boolean);
  const scored = entries.map((e, i) => {
    const own = e.says && words.length > 0 && e.says(words.join(" "));
    let sum = 0;
    for (const w of words) {
      const s = Math.max(palScore(w, e.label), ...(e.names || []).map(x => palScore(w, x) * 0.8), palScore(w, e.detail || "") * 0.3);
      if (!s && !own) return null;
      sum += s || PAL_OWN;
    }
    const r = recent.indexOf(e.id);
    return { e, i, s: sum / words.length + (e.weight || 0) + (r < 0 ? 0 : 12 - r) };
  });
  return scored.filter(Boolean).sort((a, b) => b.s - a.s || a.i - b.i).map(x => x.e);
}

// ---- what can be found -----------------------------------------------------------------------------
const PAL_NAMES = { overview: ["홈", "고장", "주의", "overview", "home"], inbox: ["질문", "결정", "확인", "inbox"], runs: ["실험", "runs"],
  gallery: ["이미지", "사진", "gallery", "media"], spend: ["비용", "돈", "spend", "cost"], research: ["판정", "작업 갈래", "research"], editor: ["editor"] };
const PAL_THEMES = { auto: "시스템 테마 따르기", light: "밝은 테마", dark: "어두운 테마" };
const PAL_RECENT = 5, PAL_RUNS = 5;  // runs drawn before the row that opens them all in 실행
const PAL_TOUCH = matchMedia("(pointer: coarse)");  // most likely no keys: neither their marks (shell.css) nor their list
// {id, group, label, face: () => the label as drawn, names, detail, glyph, shape: a run with a shape to turn, marks: () => chips, key, weight, run}
function palEntries() {
  const out = Object.keys(VIEWS).filter(v => !$("tab-" + v).hidden).map(v => ({ id: "view:" + v, group: "화면", label: VIEWS[v], names: PAL_NAMES[v],
    glyph: v, key: "g " + VIEW_KEYS[v], weight: 15, run: () => goTo(v) }));
  for (const d of (D.state && D.state.data && D.state.data.decisions_pending) || [])
    out.push({ id: "decide:" + d.id, group: "정할 것", label: askTitle(d), detail: "질문", glyph: "inbox", weight: 4, run: () => { goTo("inbox"); inboxAsk(d.id); } });
  for (const s of pendingScenes())
    out.push({ id: `scene:${s.root}/${s.path}`, group: "정할 것", label: s.name + " 조건", detail: s.said || s.path, names: [s.path], glyph: "inbox",
      marks: () => h("span", { class: "vbadge need" }, "확인 필요"), run: () => palScene(s) });
  // every run of the list, found by its title, its folder or its case; its shape is one click on
  for (const r of (D.runs && Array.isArray(D.runs.runs) && D.runs.runs) || []) {
    const shape = r.design && !r.design.too_large && mediaUrl(r.design.url), nr = r.design ? notResult(r) : null;  // no shape looks like a result here either
    out.push({ id: "run:" + r.id, group: "실행", label: runTitle(r), face: () => runLabel(r), detail: runAt(r) ? ago(runAt(r).at) + (r.started_at ? "" : " " + runAt(r).word) : "—",
      names: [runName(r), r.out_dir, r.case, shape ? "3d" : null, ...runStates(r).map(v => RUN_ST[v][3])].filter(Boolean), says: q => runSays(r, q), glyph: "runs", shape: !!shape, weight: 3,
      marks: () => [nr ? verChipOf(r, nr, true) : runMarkPair(r, true)[0], r.editor ? h("span", { class: "vbadge ed", title: EDITOR_TITLE }, "편집기") : null, flagBadges(r)], run: () => openRun(r) });
  }
  for (const c of COMMANDS) if (c.run && !c.layer && !(c.id === "shell.keys" && PAL_TOUCH.matches) && (!c.view || (VIEWS[c.view] && !$("tab-" + c.view).hidden)))
    out.push({ id: "cmd:" + c.id, group: "명령", label: c.label, detail: c.view ? VIEWS[c.view] : "", glyph: c.glyph || "right", key: c.key, weight: 5,
      run: () => { if (c.view && c.view !== VIEW) goTo(c.view); c.run(); } });
  for (const t of THEMES) out.push({ id: "theme:" + t, group: "테마", label: PAL_THEMES[t], names: ["theme " + t, THEME_LAB[t]], glyph: THEME_GLYPH[t], run: () => setTheme(t) });
  return out;
}
// A waiting scene in 내가 정할 것. The view opens it itself when it offers inboxOpen("<root>/<path>");
// otherwise its row is found by its command, unfolded and brought into sight.
function palScene(s) {
  goTo("inbox");
  if (typeof inboxOpen === "function") { inboxOpen(`${s.root}/${s.path}`); return; }
  const code = [...document.querySelectorAll("#decide code")].find(c => c.textContent === s.command);
  const row = code && code.closest("li");
  if (!row) return;
  for (let d = row.closest("details"); d; d = d.parentElement.closest("details")) d.open = true;
  row.tabIndex = -1;
  row.focus({ preventScroll: true });
  row.scrollIntoView({ block: "center" });
}

// The words when nothing fits. `missing`: the endpoints that never answered; `lost`: one of them failed.
// "없습니다" is said only of data that is here.
const PAL_DATA = ["runs", "scenes", "state"];
function palMiss(q, missing, lost) {
  if (!missing.length) return `“${q}”에 맞는 화면, 실행, 장면, 명령이 없습니다.`;
  return lost ? `기록을 다 불러오지 못해 “${q}”에 맞는 것이 있는지 알 수 없습니다. ${RETRY_KO}` : "기록을 불러오는 중입니다. 다 받으면 다시 찾습니다.";
}

// ---- the palette ---------------------------------------------------------------------------------
const PAL_MAX = 30;  // hits drawn: more than the window shows; the last line says how many there are beside them
// The hits as they are drawn. A word that many runs carry ("실패") would bury the actions under them: of more than
// PAL_RUNS that the search of 실행 finds too, the first few stand here, then the row that opens 실행 with this search,
// where every one of them is.
function palFold(hits, q) {
  const found = new Set(hits.filter(e => e.says && e.says(q))), all = palAll.filter(e => e.says && e.says(q)).length;
  if (found.size <= PAL_RUNS) return hits;
  let n = 0;
  return hits.flatMap(e => !found.has(e) || ++n < PAL_RUNS ? [e] : n > PAL_RUNS ? [] : [e, { id: "find:runs", group: "명령", label: `실행에서 “${q}” 찾기`, detail: `${all}건`, glyph: "search", once: true,
    run: () => { runsFind(q); runsHome().focus(); } }]);
}
let palAll = [], palShown = [], palAt = 0;
function palDraw(keep) {
  const q = $("pal-q").value, recent = pref("shell.recent", []);
  let groups, rest = 0;
  if (q.trim()) {
    const hits = palFold(palRank(q, palAll, recent), q.trim().split(/\s+/).join(" "));
    groups = [[null, hits.slice(0, PAL_MAX)]];
    rest = hits.length - groups[0][1].length;
  }
  else {
    const here = new Set(["view:" + VIEW, "theme:" + themeNow()]);  // where the reader already is
    const last = recent.map(id => palAll.find(e => e.id === id)).filter(e => e && !here.has(e.id)).slice(0, PAL_RECENT);
    const of = g => palAll.filter(e => e.group === g && !last.includes(e) && !here.has(e.id));
    groups = [["최근", last], ["화면", of("화면")], ["정할 것", of("정할 것").slice(0, 3)], ["실행", of("실행").slice(0, 3)],
      ["명령", of("명령")], ["테마", of("테마")]];
  }
  palShown = groups.flatMap(g => g[1]);
  const at = keep ? palShown.findIndex(e => e.id === keep) : 0;
  let n = 0;
  fill($("pal-list"), groups.filter(g => g[1].length).map(([name, list]) => h("div", { role: "group", "aria-label": name || "찾은 것" },
    name ? h("div", { class: "pal-group", "aria-hidden": "true" }, name) : null, list.map(e => palRow(e, n++)))),
    rest ? h("p", { class: "pal-more", "aria-hidden": "true" }, palRest(rest)) : null);
  shellText($("pal-none"), palShown.length ? "" : palMiss(q.trim(), PAL_DATA.filter(k => !D[k]), PAL_DATA.some(k => !D[k] && FAILED[k])));
  const more = palShown.find(e => e.once);
  if (q.trim()) said(palShown.length ? `${palShown.length + rest - (more ? 1 : 0)}건을 찾았습니다${more ? `. 실행은 앞의 ${PAL_RUNS}건만 보여 줍니다. ${more.label}, ${more.detail}` : ""}${rest ? `. 앞의 ${PAL_MAX}건만 보여 줍니다. 더 입력하면 좁혀집니다` : ""}` : $("pal-none").textContent);
  palMove(Math.max(0, at), true);
}
const palRest = n => `${n}건이 더 있습니다. 더 입력하면 좁혀집니다.`;
function palRow(e, i) {
  return h("div", { role: "option", id: "pal-" + i, class: "pal-row", "aria-selected": "false", onclick: () => palGo(i), onpointermove: ev => { if (ev.pointerType === "mouse" && palAt !== i) palMove(i); } },
    glyph(e.glyph), h("div", { class: "pal-text" }, h("span", { class: "pal-label", title: e.face ? null : e.label }, e.face ? e.face() : e.label), e.marks ? h("span", { class: "pal-marks" }, e.marks()) : null,
      e.detail ? h("span", { class: "pal-detail", title: e.detail }, e.detail) : null),
    e.key ? palKbd(e.key) : e.shape ? h("span", { class: "pal-kind", title: "모양이 있는 실행" }, sign3d()) : null);
}
const PAL_KEYS = { ArrowLeft: "←", ArrowRight: "→", ArrowUp: "↑", ArrowDown: "↓", Escape: "Esc", " ": "Space" };
// "g o" and ["ArrowLeft", "ArrowRight"] are two keys each
const palKbd = key => h("span", { class: "pal-kbd" }, (Array.isArray(key) ? key : key.split(" ")).map(k => h("kbd", null, PAL_KEYS[k] || k)));
function palMove(i, scroll) {
  const old = $("pal-" + palAt), el = $("pal-" + i);
  if (old) old.setAttribute("aria-selected", "false");
  palAt = i;
  if (el) { el.setAttribute("aria-selected", "true"); $("pal-q").setAttribute("aria-activedescendant", el.id); }
  else $("pal-q").removeAttribute("aria-activedescendant");
  $("pal-q").setAttribute("aria-expanded", String(!!el));
  if (!scroll) return;
  const list = $("pal-list");
  if (i === 0) list.scrollTop = 0; else if (i === palShown.length - 1) list.scrollTop = list.scrollHeight;  // with the line under it
  else if (el) el.scrollIntoView({ block: "nearest" });
}
function palGo(i) {
  const e = palShown[i];
  if (!e) return;
  if (!e.once) setPref("shell.recent", [e.id, ...pref("shell.recent", []).filter(x => x !== e.id)].slice(0, PAL_RECENT + 3));
  const stay = e.group === "테마";
  layerShut($("palette"));
  if (!stay) for (const id of ["drawer", "lb", "v3d"]) layerShut($(id));  // what opens next takes their place in the history, too
  if (e.group === "화면") $("view-title").focus({ preventScroll: true });
  e.run();
}
// An open screen keyboard covers the page without making it smaller: only the visual viewport knows what is
// left. The window ends there, so the last row can be scrolled into sight.
function palFit() {
  const v = window.visualViewport, d = $("palette");
  if (!v || !d.open || v.scale > 1.01) return;
  d.style.setProperty("--pal-seen", Math.round(v.height) + "px");
  d.style.setProperty("--pal-top", Math.round(v.offsetTop) + "px");
}
// Never over another window that waits for an answer (the run confirmation).
const PAL_OVER = ["drawer", "lb", "v3d", "keys", "more"];
function openPalette() {
  const d = $("palette");
  if (d.open) { layerShut(d); return; }
  if ([...document.querySelectorAll("dialog[open]")].some(x => !PAL_OVER.includes(x.id))) return;
  for (const id of ["keys", "more"]) layerShut($(id));
  PAL_SEEN.clear();
  palAll = palEntries();
  $("pal-q").value = "";
  layer({ dialog: d, again: openPalette });
  palDraw();
  palFit();
  $("pal-q").focus();
}
// New data while the window is open (it can open before the first answer): the list is drawn again
// only when what can be found changed (or nothing was found so far), and the reader's row stays the chosen one.
function palNews() {
  if (!$("palette").open) return;
  const ids = palAll.map(e => e.id).join("\n"), all = palEntries();
  if (palShown.length && all.map(e => e.id).join("\n") === ids) return;
  palAll = all;
  palDraw(palAt > 0 && palShown[palAt] ? palShown[palAt].id : null);
}
function setupPalette() {
  const q = $("pal-q"), d = $("palette");
  if (/Mac|iPhone|iPad/.test(navigator.platform)) $("palette-key").textContent = "⌘K";
  $("palette-open").addEventListener("click", openPalette);
  $("pal-close").addEventListener("click", () => layerShut(d));
  d.addEventListener("click", e => { if (e.target === d) layerShut(d); });
  q.addEventListener("input", () => palDraw());
  if (window.visualViewport) for (const t of ["resize", "scroll"]) visualViewport.addEventListener(t, palFit);
  q.addEventListener("keydown", e => {
    if (e.isComposing) return;  // the key belongs to the Hangul being typed
    const n = palShown.length, j = { ArrowDown: palAt + 1, ArrowUp: palAt - 1, PageDown: Math.min(n - 1, palAt + 8), PageUp: Math.max(0, palAt - 8) }[e.key];
    if (e.key === "Enter") { e.preventDefault(); palGo(palAt); }
    else if (j != null && n) { e.preventDefault(); palMove((j + n) % n, true); }
  });
}

// ---- shortcuts -------------------------------------------------------------------------------------
const PAL_G_MS = 2000;  // how long "g" waits for its letter
let palG = 0;
const palTyping = el => !!el && !!el.closest && !!el.closest('textarea, select, [contenteditable=""], [contenteditable="true"], input:not([type="checkbox"]):not([type="radio"]):not([type="button"]):not([type="range"])');
// The command of a key: the shown view's own first, then one of every view. With a dialog on top (`layer`, its
// id) only that dialog's own, and the list of keys. A command without run() is only listed.
function palCommand(key, view, list, layer = null) {
  const of = list.filter(c => c.run && [].concat(c.key).includes(key)), any = of.find(c => !c.view && !c.layer) || null;
  return layer ? of.find(c => c.layer === layer) || (key === "?" ? any : null) : of.find(c => c.view === view) || any;
}
// ↓ from a view's title enters its list at the row that is chosen, else at the first. A view without one, or whose
// list is empty, scrolls as ever.
const PAL_LISTS = { runs: () => runsShown($("runs").querySelector(".runs-table tbody .ttl")), spend: () => runsShown($("view-spend").querySelector(".spend-table tbody .c-run button")),
  inbox: () => INBOX.el && inboxRows().find(r => r.tabIndex === 0 && runsShown(r)) };
function palEnter(e) {
  const row = e.shiftKey || e.target !== $("view-title") || !PAL_LISTS[VIEW] ? null : PAL_LISTS[VIEW]();
  if (!row) return false;
  row.focus();
  return true;
}
// A control that reads the arrows itself keeps them.
const palOwnKeys = el => !!el && !!el.closest && !!el.closest('input[type="range"], input[type="radio"], video, audio, [role="radiogroup"], [role="slider"]');
function palWaitG(on) {
  clearTimeout(palG);
  palG = on ? setTimeout(() => palWaitG(false), PAL_G_MS) : 0;
  document.body.toggleAttribute("data-go", on);  // the rail shows its letters meanwhile
}
document.addEventListener("keydown", e => {
  const key = keyName(e), on = topDialog();
  if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && key.toLowerCase() === "k") { e.preventDefault(); openPalette(); return; }
  if (e.defaultPrevented || e.isComposing || e.ctrlKey || e.metaKey || e.altKey || palTyping(e.target)) return;
  if (e.repeat && /^[a-z/?]$/i.test(key)) return;  // a held letter acts once, a held arrow or + goes on
  if (key.length > 1 && palOwnKeys(e.target)) return;
  if (palG && !on && key !== "Shift") {
    palWaitG(false);
    const v = Object.keys(VIEW_KEYS).find(x => VIEW_KEYS[x] === key);
    if (v && !$("tab-" + v).hidden) { e.preventDefault(); goTo(v); $("view-title").focus({ preventScroll: true }); }
    return;
  }
  if (key === "g" && !on) { palWaitG(true); return; }
  if (key === "ArrowDown" && !on && palEnter(e)) { e.preventDefault(); return; }
  const c = palCommand(key, VIEW, COMMANDS, on && on.id);
  if (c) { e.preventDefault(); c.run(key); }
});
// The keys of what lies open, by dialog: their heading in the list, where the dialog's own name may be a run's.
const KEY_LAYERS = { drawer: "실행 기록", lb: "그림 크게 보기", v3d: "3D 보기" };
function openKeys() {
  const mac = $("palette-key").textContent === "⌘K", d = $("keys"), on = topDialog();
  if (d.open && !HIST.redraw) { layerShut(d); return; }  // "?" again
  const list = (name, rows) => rows.length ? h("section", null, h("h3", null, name), h("dl", null, rows.map(([k, t]) => h("div", null, h("dt", null, t), h("dd", null, palKbd(k)))))) : null;
  const of = v => COMMANDS.filter(c => c.key && (c.layer || c.view || null) === v).map(c => [c.key, c.label]);
  const layers = Object.keys(KEY_LAYERS), here = on && layers.includes(on.id) ? on.id : null;
  const views = Object.keys(VIEWS).filter(v => !$("tab-" + v).hidden);
  fill($("keys-body"), h("div", { class: "keys-cols" }, here && list(KEY_LAYERS[here], of(here)), list("어디서나", [[mac ? "⌘ K" : "Ctrl K", "찾기"], ...of(null)]),
    list("화면 이동", views.map(v => ["g " + VIEW_KEYS[v], VIEWS[v]])),
    [VIEW, ...views.filter(v => v !== VIEW)].map(v => list(VIEWS[v], PAL_LISTS[v] ? [...of(v), ["ArrowDown", "제목에서 목록으로"]] : of(v))),
    layers.filter(l => l !== here).map(l => list(KEY_LAYERS[l], of(l)))));
  layer({ dialog: d, again: openKeys });
  d.focus();
}
function setupKeys() {
  const d = $("keys");
  $("keys-open").addEventListener("click", openKeys);
  $("keys-close").addEventListener("click", () => layerShut(d));
  d.addEventListener("click", e => { if (e.target === d) layerShut(d); });
}
command({ id: "shell.refresh", label: "새로 고침", key: "u", glyph: "reset", run: () => refreshByHand() });
command({ id: "shell.keys", label: "단축키 보기", key: "?", glyph: "keyboard", run: () => openKeys() });
command({ id: "shell.close", label: "열린 창 닫기", key: "Escape" });
setupPalette();
setupKeys();
