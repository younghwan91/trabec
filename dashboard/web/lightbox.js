// trabec research dashboard: the lightbox around media.js's gallery.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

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
