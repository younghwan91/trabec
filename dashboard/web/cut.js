// trabec research dashboard: the part in a render, cut out of its plot, for every view that shows a render small.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// A render is a matplotlib figure: the part in blue on grey axes, drawn twice side by side when it is
// about 2:1. A small plate shows the part, not the plot: partCrop finds it by its colour.
//   partPicture(url, m, { aspect = 4 / 3, half = "left", ...more })
//     -> the plate, a span.part-pic.pic as wide as its place (its look: app.css): the picture cut to the part, or the
//        whole picture where the cut finds none. The mark beside it is the caller's: it never goes with the cut.
//     url, m   mediaUrl(m.url) and the file's record (/api/media)
//     aspect   the whole plate's width / height
//     half     of a wide figure: "left", "right", or "both": its two plots side by side, each filled by its part.
//              Any other figure is one plot, whatever `half` says
//     more     galleryPlate's options (media.js). `eager` is true here: { eager: false } for a long list
// px: RGBA of a w x h copy; view: how much of the width to look at; aspect: the plate's, width / height.
// -> {box: the cut {x, y, w, h}, clip: the sides {l, t, r, b} of the picture to hide so that no axis
// number shows, whole or cut}, all in the copy's pixels; null when no part is found (the picture stays whole).
function partCrop(px, w, h, view, aspect) {
  const x1 = Math.round(w * view), P = { l: w, t: h, r: -1, b: -1 };
  let n = 0;
  for (let y = 0; y < h; y++) for (let x = 0, i = 4 * y * w; x < x1; x++, i += 4) {
    if (px[i + 3] <= 128 || Math.max(px[i], px[i + 1], px[i + 2]) - Math.min(px[i], px[i + 1], px[i + 2]) < 50) continue;
    n++;
    if (x < P.l) P.l = x; if (x > P.r) P.r = x; if (y < P.t) P.t = y; if (y > P.b) P.b = y;
  }
  if (n < w * h * 0.0005) return null;
  const pw = P.r - P.l + 1, ph = P.b - P.t + 1, pad = 0.07 * Math.max(pw, ph);
  const bw = Math.max(pw + 2 * pad, (ph + 2 * pad) * aspect), bh = bw / aspect;
  const box = { x: P.l + pw / 2 - bw / 2, y: P.t + ph / 2 - bh / 2, w: bw, h: bh };
  // how far each side may reach beyond the part before it meets a number. One straight beside the part
  // can only be hidden from its own side; one in a corner from the side that loses less.
  const far = { l: P.l, t: P.t, r: x1 - 1 - P.r, b: h - 1 - P.b };
  const room = { l: P.l - box.x, t: P.t - box.y, r: box.x + bw - P.r, b: box.y + bh - P.b };
  const seen = partNumbers(px, w, h, x1).filter(t => t.r >= box.x && t.l <= box.x + bw && t.b >= box.y && t.t <= box.y + bh)
    .map(t => { const d = { l: P.l - t.r, t: P.t - t.b, r: t.l - P.r, b: t.t - P.b }; return [d, Object.keys(d).filter(k => d[k] > 0)]; })
    .filter(([, out]) => out.length).sort((a, b) => a[1].length - b[1].length);
  for (const [d, out] of seen) {
    if (out.some(k => d[k] > far[k])) continue;  // hidden already
    const side = out.reduce((a, k) => room[k] - d[k] < room[a] - d[a] ? k : a);
    far[side] = Math.max(0, d[side] - 1 - Math.ceil(w / 400));  // with its soft edge
  }
  return { box, clip: { l: P.l - far.l, t: P.t - far.t, r: w - 1 - P.r - far.r, b: h - 1 - P.b - far.b } };
}
// The boxes {l, t, r, b} of the small dark grey shapes: the figures and letters of the axes. The axis
// lines are dark too, but long, and may show.
function partNumbers(px, w, h, x1) {
  const dark = new Uint8Array(w * h), out = [], long = w * 0.05;
  for (let y = 0; y < h; y++) for (let x = 0; x < x1; x++) {
    const i = 4 * (y * w + x), max = Math.max(px[i], px[i + 1], px[i + 2]);
    if (px[i + 3] > 128 && max < 170 && max - Math.min(px[i], px[i + 1], px[i + 2]) < 40) dark[y * w + x] = 1;
  }
  for (let s = 0; s < dark.length; s++) {
    if (!dark[s]) continue;
    const t = { l: w, t: h, r: 0, b: 0 }, todo = [s];
    dark[s] = 0;
    while (todo.length) {
      const k = todo.pop(), x = k % w, y = (k - x) / w;
      t.l = Math.min(t.l, x); t.r = Math.max(t.r, x); t.t = Math.min(t.t, y); t.b = Math.max(t.b, y);
      for (let v = Math.max(0, y - 1); v <= Math.min(h - 1, y + 1); v++) for (let u = Math.max(0, x - 1); u <= Math.min(w - 1, x + 1); u++)
        if (dark[v * w + u]) { dark[v * w + u] = 0; todo.push(v * w + u); }
    }
    if (Math.max(t.r - t.l, t.b - t.t) < long && t.b - t.t + t.r - t.l > 1) out.push(t);
  }
  return out;
}
// width / height of a figure with two plots
const PART_WIDE = [1.8, 2.05];
const PART_CUTS = new Map();  // file version, aspect and half -> the styles of the cut, one per picture on the plate; null: the whole; a promise while it is worked out
// One plot's cut: `right`: the second plot of a wide figure, moved to where the first one is; `of`: how many plots
// the plate shows, `at`: which of them this is.
function partCut(pic, aspect, wide, right, of, at) {
  const r = pic.width / pic.height, w = Math.min(1500, pic.width), hh = Math.round(w / r), off = right ? w / 2 : 0;
  const g = new OffscreenCanvas(w, hh).getContext("2d", { willReadFrequently: true });
  g.drawImage(pic, -off, 0, w, hh);
  const c = partCrop(g.getImageData(0, 0, w, hh).data, w, hh, wide ? 0.5 : 1, aspect / of);
  return c && partStyles(c, w, hh, off, of, at);
}
// The cut as styles of the <img>, in shares of the plate and of the picture. Beside another plot it ends at its own edge.
function partStyles({ box, clip }, w, hh, off, of, at) {
  const pc = (v, all) => (v / all * 100).toFixed(2) + "%", l = clip.l + off, r = clip.r - off, x = box.x + off;
  return { width: pc(w, box.w * of), left: pc(at * box.w - x, box.w * of), top: pc(-box.y, box.h),
    clipPath: `inset(${pc(clip.t, hh)} ${pc(at < of - 1 ? Math.max(r, w - x - box.w) : r, w)} ${pc(clip.b, hh)} ${pc(at ? Math.max(l, x) : l, w)})` };
}
function partCuts(pic, aspect, half) {
  const r = pic.width / pic.height, wide = r >= PART_WIDE[0] && r <= PART_WIDE[1];
  const plots = !wide ? [false] : half === "both" ? [false, true] : [half === "right"];
  const cuts = plots.map((right, at) => partCut(pic, aspect, wide, right, plots.length, at));
  return cuts.every(Boolean) ? cuts : null;
}
// Finding the part takes 25 ms a plot, 100 on a slow computer, and a gallery brings two dozen pictures at once: a worker
// does it, running this same file, one after the other, so that no frame of the page waits for it. It takes the file from
// the browser's cache, where the <img> has just put it: handing over its pixels would cost the page as much again.
const PART_WORK = { worker: null, asked: new Map(), n: 0 };
function partAsk(url, aspect, half) {  // -> a promise of partCuts()'s answer; null when it cannot be worked out
  if (!PART_WORK.worker) {
    const w = PART_WORK.worker = new Worker("cut.js"), end = (id, cuts) => { const done = PART_WORK.asked.get(id); PART_WORK.asked.delete(id); if (done) done(cuts); };
    w.onmessage = e => end(e.data.id, e.data.cuts);
    w.onerror = () => { for (const id of [...PART_WORK.asked.keys()]) end(id, null); };  // whole pictures, never none
  }
  return new Promise(done => {
    PART_WORK.asked.set(++PART_WORK.n, done);
    PART_WORK.worker.postMessage({ id: PART_WORK.n, url, aspect, half });
  });
}
if (typeof document === "undefined" && typeof importScripts === "function") {
  let last = Promise.resolve();
  const answer = async ({ id, url, aspect, half }) => {
    let cuts = null;
    try {
      const pic = await createImageBitmap(await (await fetch(url)).blob());
      cuts = partCuts(pic, aspect, half);
      pic.close();
    } catch (e) { /* unreadable: the whole picture */ }
    postMessage({ id, cuts });
  };
  onmessage = e => { last = last.then(() => answer(e.data)); };
}
function partPicture(url, m, { aspect = 4 / 3, half = "left", onload = null, ...more } = {}) {
  const key = [url, m.file_mtime, aspect, half].join("|"), plate = h("span", { class: "part-pic pic", style: `aspect-ratio: ${aspect}` });
  const show = (img, cuts) => {
    plate.querySelectorAll(".part-two").forEach(x => x.remove());
    plate.classList.toggle("cut", !!cuts);
    if (cuts) Object.assign(img.style, cuts[0]);
    if (cuts && cuts[1]) {  // the same file once more, from the browser's memory
      const two = img.cloneNode();
      two.classList.add("part-two", "in");
      two.setAttribute("alt", "");
      Object.assign(two.style, cuts[1]);
      plate.append(two);
    }
    img.classList.add("in");
  };
  return add(plate, [galleryPlate(m, { eager: true, ...more, onload: async img => {  // media.js: a picture that does not come says so and is asked for again
    if (onload) onload(img);
    if (!PART_CUTS.has(key)) PART_CUTS.set(key, partAsk(url, aspect, half).then(cuts => { PART_CUTS.set(key, cuts); return cuts; }));
    const cuts = PART_CUTS.get(key);
    show(img, cuts instanceof Promise ? await cuts : cuts);
  } })]);
}
