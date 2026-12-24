// trabec research dashboard: 내가 정할 것: pending decisions and scenes that wait for a person.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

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
