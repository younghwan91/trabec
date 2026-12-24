// One request for the whole dashboard: the page (app.js and the views), the editor and the enrolment page
// (both through editor-form.js) ask the server with askServer(). A classic script of index.html and, for
// enroll.html and the tests, a module without exports: both give the one global askServer.
"use strict";

const ASK_LIMIT_MS = 20000;  // under the page's 30 s refresh, so no two rounds pile up
const ASK_SILENT = "서버가 응답하지 않습니다.", ASK_UNREAD = "서버의 답을 이해하지 못했습니다.";
// The server's page (header x-trabec-page, a hash of web/ at its start): `first` is what this page was loaded
// with, `now` what answered last. Two of them: this page is an old one (shell.js says so).
const PAGE_ID = { first: null, now: null };

// Never rejects and always ends. `init` goes to fetch() as it is; beside it:
//   limit   ms until the wait is over (default ASK_LIMIT_MS); an end by the limit reads as no answer
//   as      "json" (default), "bytes" (an ArrayBuffer), or "response": the Response itself, once its head is
//           here; the limit then ends with the head and reading the body is the caller's business
//   have    the tag (ETag) of the answer the caller already holds: when it comes again, `same` is true and body
//           null, and nothing was parsed. The browser asks the server "still the same?" by itself (cache: "no-cache")
//           for whatever the server lets it keep; what it may not keep says so (no-store: the editor, live frames)
//   signal  the caller's own: its abort ends the request with why "stopped"
// -> {status, ok, body, offline, why, text, raw, tag, same}
//   why     null: `body` is the answer. "silent": no answer (also a proxy's bare 502 or 504, which `tailscale
//           serve` gives for a server that is not there). "http": the server refused or failed, `status` says
//           how and `body` holds what it said. "unread": an answer that is not what was asked for. "stopped".
//   ok      why is null; offline: why is "silent"
//   text    the reader's sentence, "" when ok: the server's own Korean `error`, else what happened
//   raw     the browser's words or the status, for a tooltip
// After "silent" and after 5xx nobody knows whether the server did what was asked.
async function askServer(url, { limit = ASK_LIMIT_MS, as = "json", have = null, signal = null, ...init } = {}) {
  const end = new AbortController(), stop = () => end.abort();
  const timer = setTimeout(stop, limit), out = (why, status, body, text, raw, tag = null, same = false) =>
    ({ status, ok: !why, body, offline: why === "silent", why, text, raw, tag, same });
  const failed = err => signal && signal.aborted ? out("stopped", 0, null, "", "stopped")
    : out("silent", 0, null, ASK_SILENT, end.signal.aborted ? `no answer in ${limit / 1000} s` : String((err && err.message) || err));
  if (signal) signal.aborted ? stop() : signal.addEventListener("abort", stop, { once: true });
  try {
    const r = await fetch(url, { cache: "no-cache", ...init, signal: end.signal });
    const id = r.headers && r.headers.get("x-trabec-page");
    if (id) { PAGE_ID.first = PAGE_ID.first || id; PAGE_ID.now = id; }
    if (r.ok && as === "response") return out(null, r.status, r, "", "");
    if (r.ok && as === "bytes") return out(null, r.status, await r.arrayBuffer(), "", "");
    const tag = r.ok && r.headers && r.headers.get("etag") || null;
    const said = await r.text();  // cut off on its way: no answer, as before its head
    if (tag && tag === have) return out(null, r.status, null, "", "", tag, true);
    let body = null, json = true;
    try { body = JSON.parse(said); } catch (e) { json = false; }
    if (r.ok) return json ? out(null, r.status, body, "", "", tag) : out("unread", r.status, null, ASK_UNREAD, "not JSON");
    if (!json && (r.status === 502 || r.status === 504)) return out("silent", r.status, null, ASK_SILENT, "HTTP " + r.status);
    const own = body && typeof body.error === "string" && body.error;
    return out("http", r.status, body, own || `서버가 오류로 답했습니다(HTTP ${r.status}).`, "HTTP " + r.status);
  } catch (err) { return failed(err); } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener("abort", stop);
  }
}
if (!globalThis.askServer) globalThis.askServer = askServer;

// The page's first script asks for its sources (data-early in index.html) before the other scripts are here.
// askEarly(url, init) takes such an answer over, once; it asks anew when there is none or it was asked for long ago.
const EARLY = new Map(), EARLY_MS = 10000;
for (const k of ((typeof document === "object" && document.currentScript && document.currentScript.dataset.early) || "").split(" ").filter(Boolean)) EARLY.set("/api/" + k, { at: Date.now(), got: askServer("/api/" + k) });
function askEarly(url, init) {
  const e = EARLY.get(url);
  EARLY.delete(url);
  return e && Date.now() - e.at < EARLY_MS ? e.got : askServer(url, init);
}
