// The scan button in the search boxes (the owner, 7 Dec 2026: "add a barcode scan button to the search"): the phone's
// camera in a sheet (scan_sheet.html), read by the browser's own barcode reader (BarcodeDetector), then a search for
// the number under the bars, which opens the product when one has it (web.views.search_page, catalogue/codes.py).
// The button stays hidden where the browser has no barcode reader or no camera (iPhones today, most desktops): the
// number can still be typed. Nothing is recorded and no picture leaves the phone: only the number is searched for.
(() => {
  const buttons = document.querySelectorAll("[data-scan]");
  const sheet = document.querySelector("[data-scan-sheet]");
  if (!buttons.length || !sheet || !sheet.showModal) return;
  if (!("BarcodeDetector" in window) || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;

  const WANTED = ["ean_13", "ean_8", "upc_a", "upc_e"];   // the barcodes on shop products
  const LOOK_EVERY = 250;                                  // milliseconds between looks at the camera
  const video = sheet.querySelector("[data-scan-view]");
  const status = sheet.querySelector("[data-scan-status]");
  const hint = status.textContent;
  let detector = null;
  let stream = null;
  let timer = 0;

  const stop = () => {
    clearTimeout(timer);
    timer = 0;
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
  const open = async () => {
    status.textContent = hint;
    sheet.showModal();
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false });
    } catch (e) {
      status.textContent = status.dataset.scanDenied;
      return;
    }
    if (!sheet.open) { stop(); return; }   // closed while the browser asked for the camera
    video.srcObject = stream;
    try { await video.play(); } catch (e) { /* shown anyway once the camera sends a picture */ }
    look();
  };

  sheet.addEventListener("close", stop);
  sheet.querySelector("[data-scan-close]").addEventListener("click", () => sheet.close());
  sheet.addEventListener("click", (event) => { if (event.target === sheet) sheet.close(); });   // a tap beside it
  addEventListener("pagehide", stop);
  BarcodeDetector.getSupportedFormats().then((formats) => {
    const can = WANTED.filter((format) => formats.includes(format));
    if (!can.length) return;
    detector = new BarcodeDetector({ formats: can });
    buttons.forEach((button) => { button.hidden = false; button.addEventListener("click", open); });
  }).catch(() => { /* no reader after all: the buttons stay hidden */ });
})();
