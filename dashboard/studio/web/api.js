// The studio's routes. ask() never rejects: {ok, status, body, error}, the error as the server gives it
// ({field, en, ko, detail?, latest?}) or, without one, in the page's own words. `lost`: nobody answered
// at all, which onLost() hears of; `bytes`: the body as it is, not JSON; `left`: the page gave the request up itself (signal).

import { EN, KO } from "./words.js";

const LIMIT_MS = 30000;
export const PREVIEW_MS = 150000;  // the server ends a preview after 60 s; it may wait for another's
const own = key => ({ field: null, en: EN[key], ko: KO[key] });
let hear = () => {};
export function onLost(f) { hear = f; }

export async function ask(url, body, { signal = null, limit = LIMIT_MS, bytes = false } = {}) {
  const clock = AbortSignal.timeout(limit), signals = signal ? [signal, clock] : [clock];
  const init = { signal: AbortSignal.any(signals), cache: "no-store" };
  if (body !== undefined) Object.assign(init, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  let status = 0;
  try {
    const r = await fetch(url, init);
    status = r.status;
    if (bytes && r.ok) return { ok: true, status, body: new Uint8Array(await r.arrayBuffer()) };
    const got = await r.json();
    if (r.ok) return { ok: true, status, body: got };
    return { ok: false, status, body: got, error: got.error?.en ? got.error : own("error.answer") };
  } catch (e) {
    if (signal?.aborted) return { ok: false, status: 0, left: true, error: own("error.answer") };
    if (clock.aborted) return { ok: false, status: 0, error: own("error.slow") };
    if (status) return { ok: false, status, error: own("error.answer") };
    hear();
    return { ok: false, status: 0, lost: true, error: own("error.lost") };
  }
}
