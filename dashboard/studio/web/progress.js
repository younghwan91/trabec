// What the page of a run works out from what the run writes. No DOM; tests/dashboard/studio/
// test_page_run_js.py runs it in node.

const finite = Number.isFinite;

// How long the recent steps took, as measured between two frames; never a forecast. Frames written before
// `since` (epoch seconds) are an earlier part of the run: the wait after them is no step.
const RECENT_S = 20, AT_LEAST = 3;
export class Pace {
  constructor(since) { this.since = since || 0; this.seen = []; }
  saw({ step, t_wall: at }) {
    const last = this.seen.at(-1);
    if (!finite(at) || at < this.since || (last && step <= last.step)) return;
    this.seen.push({ step, at });
    while (this.seen.length > AT_LEAST && at - this.seen[0].at > RECENT_S) this.seen.shift();
  }
  now() {  // seconds a step, or null
    const [first] = this.seen, last = this.seen.at(-1);
    return this.seen.length < 2 ? null : (last.at - first.at) / (last.step - first.step);
  }
}

// The objective over the steps, [[step, J], ...], in percent of its first value: {from, to, now, high, low,
// points: [{step, part, x, y}]} with x and y from 0 to 1, y from the top. Null without two steps to compare.
export function curve(steps) {
  const all = steps.filter(([step, j]) => finite(step) && finite(j)), base = all[0]?.[1];
  if (all.length < 2 || !(base > 0)) return null;
  const parts = all.map(([, j]) => 100 * j / base), high = Math.max(...parts), low = Math.min(...parts);
  const from = all[0][0], to = all.at(-1)[0];
  const points = all.map(([step], i) => ({ step, part: parts[i], x: (step - from) / (to - from || 1), y: high > low ? (high - parts[i]) / (high - low) : 0.5 }));
  return { from, to, now: parts.at(-1), high, low, points };
}

// A time as a word of the table and its values.
export function duration(seconds) {
  const s = Math.max(0, Math.round(seconds < 1 ? 0 : seconds)), min = Math.floor(s / 60), hours = Math.floor(min / 60);
  if (hours) return ["time.hours", { hours, min: min % 60 }];
  return min ? ["time.min", { min, s: s % 60 }] : ["time.s", { s }];
}

export const rounded = (v, digits) => finite(v) ? Number(v.toPrecision(digits)) : null;
// A spread that is only the rounding of its mean is none.
export const spread = (mean, std) => finite(mean) && finite(std) && std <= 1e-9 * Math.abs(mean) ? 0 : std ?? null;
