// The scan button in the search boxes (the owner, 7 Dec 2026: "add a barcode scan button to the search"): the phone's
// camera in a sheet (scan_sheet.html), read by the browser's own barcode reader (BarcodeDetector), then a search for
// the number under the bars, which opens the product when one has it (web.views.search_page, catalogue/codes.py).
// The button stays hidden where the browser has no barcode reader or no camera (iPhones today, most desktops): the
// number can still be typed. Nothing is recorded and no picture leaves the phone: only the number is searched for.
//
// Made easier to read with (the owner, the same day, after trying it on a tin: "it was hard to get it to do it. Maybe,
// is there a tap to refresh camera?"): a sharp picture asked for, where the camera first gave a small one; focus that
// keeps adjusting, and a little zoom, so the box can be held far enough away to be in focus; a tap on the picture to
// focus again (or, where the camera cannot be told to, to start it again); and after a few seconds without a
// barcode, a line saying to try further away or take a photo of the front (the sheet's own button, ask-input.js).
(() => {
  const buttons = document.querySelectorAll("[data-scan]");
  const sheet = document.querySelector("[data-scan-sheet]");
  // theme_head.html drew the buttons from the first paint where a reader and a camera exist (can-scan), so the search
  // box keeps its width; where they cannot work after all, they go again.
  const none = () => document.documentElement.classList.remove("can-scan");
  if (!buttons.length || !sheet || !sheet.showModal) { none(); return; }
  if (!("BarcodeDetector" in window) || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;

  const WANTED = ["ean_13", "ean_8", "upc_a", "upc_e"];   // the barcodes on shop products
  const LOOK_EVERY = 150;                                  // milliseconds between looks at the camera
  const SLOW_AFTER = 8000;                                 // milliseconds without a barcode before the slow line
  const REFOCUS = 1200;                                    // milliseconds a one-off focus is given
  const ZOOM = 2;                                          // how far in, where the camera can
  const CAMERA = { facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 } };
  const video = sheet.querySelector("[data-scan-view]");
  const status = sheet.querySelector("[data-scan-status]");
  const photo = sheet.querySelector("[data-scan-photo]");
  const retry = sheet.querySelector("[data-scan-retry]");
  const hint = status.textContent;
  let detector = null;
  let stream = null;
  let timer = 0;
  let slow = 0;

  const stop = () => {
    clearTimeout(timer);
    clearTimeout(slow);
    timer = slow = 0;
    if (stream) stream.getTracks().forEach((track) => track.stop());
    stream = null;
    video.srcObject = null;
  };
  const search = (code) => {
    stop();
    location.href = `${sheet.dataset.scanSearch}?${new URLSearchParams({ q: code })}`;
  };
  const look = async () => {
    if (!stream) return;
    try {
      const found = (await detector.detect(video)).find((code) => /^\d{8,14}$/.test(code.rawValue));
      if (found) { search(found.rawValue); return; }
    } catch (e) { /* the camera has no picture yet: look again */ }
    timer = setTimeout(look, LOOK_EVERY);
  };
  // What this camera can be told: nothing on a camera that does not say.
  const able = () => {
    const track = stream && stream.getVideoTracks()[0];
    return { track, can: track && track.getCapabilities ? track.getCapabilities() : {} };
  };
  const tune = async () => {
    const { track, can } = able();
    const asked = {};
    if ((can.focusMode || []).includes("continuous")) asked.focusMode = "continuous";
    if (can.zoom && can.zoom.max >= ZOOM) asked.zoom = Math.max(can.zoom.min || 1, ZOOM);
    if (!track || !Object.keys(asked).length) return;
    try { await track.applyConstraints({ advanced: [asked] }); } catch (e) { /* the camera as it comes */ }
  };
  // The camera did not start (refused, or its question only dismissed): no empty picture, a line saying so, and a
  // button to ask again. The app's testers, 10 Dec 2026: "The camera is blocked ... even though nothing was blocked.
  // There's no retry button, and a large empty grey box remains."
  const off = (isOff) => {
    video.hidden = isOff;
    if (retry) retry.hidden = !isOff;
  };
  const start = async () => {
    off(false);
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: CAMERA, audio: false });
    } catch (e) {
      status.textContent = status.dataset.scanDenied;
      off(true);
      return;
    }
    if (!sheet.open) { stop(); return; }   // closed while the browser asked for the camera
    video.srcObject = stream;
    try { await video.play(); } catch (e) { /* shown anyway once the camera sends a picture */ }
    await tune();
    look();
    clearTimeout(slow);
    slow = setTimeout(() => { if (stream) status.textContent = status.dataset.scanSlow; }, SLOW_AFTER);
  };
  const open = () => {
    status.textContent = hint;
    sheet.showModal();
    start();
  };
  // A tap on the picture: focus once and go back to adjusting, or start the camera again where it takes no telling.
  const refocus = async () => {
    const { track, can } = able();
    if (!track) return;
    if ((can.focusMode || []).includes("single-shot")) {
      try {
        await track.applyConstraints({ advanced: [{ focusMode: "single-shot" }] });
        setTimeout(tune, REFOCUS);
        return;
      } catch (e) { /* start it again instead */ }
    }
    stop();
    status.textContent = hint;
    start();
  };

  sheet.addEventListener("close", stop);
  sheet.querySelector("[data-scan-close]").addEventListener("click", () => sheet.close());
  sheet.addEventListener("click", (event) => { if (event.target === sheet) sheet.close(); });   // a tap beside it
  video.addEventListener("click", refocus);
  if (retry) retry.addEventListener("click", () => { status.textContent = hint; start(); });
  // The sheet's Take a photo of the front: the camera is let go first, as the phone's own camera needs it.
  if (photo) photo.addEventListener("click", () => sheet.close());
  addEventListener("pagehide", stop);
  BarcodeDetector.getSupportedFormats().then((formats) => {
    const can = WANTED.filter((format) => formats.includes(format));
    if (!can.length) { none(); return; }
    detector = new BarcodeDetector({ formats: can });
    buttons.forEach((button) => { button.hidden = false; button.addEventListener("click", open); });
  }).catch(none);
})();
