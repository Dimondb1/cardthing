// The refer a friend card: while the keyring offer is open, a small card invites the visitor to refer a friend. Only
// once the visitor has shown interest, saving a product to the watchlist, asking for an alert or going to a
// shop (ripraptor.keen, site.js; a review, 1 Dec 2026: "delay PWA and referral banners until after a high-intent
// action"), on a page after that, at most once a day, and only as a page opens: never once the visitor has touched
// the page. "No thanks" means never again in this
// browser, and so does asking for a link (the pages after the form load this file with data-refer-asked).
// One card at a time: it waits while the analytics, home screen or Trustpilot review card is up. Nothing here talks to the server.
// Without JavaScript the card never shows and the footer link is still there.
(() => {
  const DONE = "ripraptor.refer";          // "done" once dismissed or once a link was asked for
  const KEEN = "ripraptor.keen";           // the day of the visitor's first save, alert or shop (site.js)
  const SHOWN = "ripraptor.refer.shown";   // the day it last showed, so at most once a day
  const SOON = 300;                        // milliseconds after the page opens: time for it to be drawn
  const get = (key) => {
    for (const name of ["localStorage", "sessionStorage"]) {
      try { const value = window[name].getItem(key); if (value !== null) return value; } catch (e) { /* storage blocked */ }
    }
    return null;
  };
  const set = (key, value) => {
    try { localStorage.setItem(key, value); return; } catch (e) { /* private mode or full */ }
    try { sessionStorage.setItem(key, value); } catch (e) { /* this page only, then */ }
  };
  const today = () => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  };

  const script = document.currentScript;
  if (script && script.hasAttribute("data-refer-asked")) { set(DONE, "done"); return; }
  const card = document.querySelector("[data-refer-card]");
  if (!card || get(DONE) === "done") return;

  // Read once, as the page opens: interest shown on this page is asked about on a later one.
  if (!get(KEEN) || get(SHOWN) === today()) return;

  const other = () => document.querySelector(
    "[data-consent]:not([hidden]), [data-install]:not([hidden]), [data-review-card]:not([hidden])");
  const onKey = (e) => { if (e.key === "Escape" && !e.defaultPrevented) hide(); };
  let timer = 0;
  let shown = false;
  const hide = () => {
    const hadFocus = card.contains(document.activeElement);
    card.classList.remove("is-shown");
    card.hidden = true;
    removeEventListener("keydown", onKey);
    if (hadFocus) {
      const main = document.getElementById("main");
      if (main) { main.setAttribute("tabindex", "-1"); main.focus({ preventScroll: true }); }
    }
  };
  const show = () => {
    quiet();
    if (shown || other() || document.hidden) return;   // another card is up: try again on a later page
    shown = true;
    set(SHOWN, today());
    card.hidden = false;
    requestAnimationFrame(() => card.classList.add("is-shown"));
    addEventListener("keydown", onKey);
  };
  // It comes up as the page opens or not on this page: once the visitor has touched the page (a tap, a key, a scroll)
  // it waits for a later page, so it never slides in under a thumb. The app's testers, 10 Dec 2026: the card "appears
  // as the user taps, the tap is lost". Until then it waited a few seconds, or for half the page to be scrolled.
  const TOUCHES = ["pointerdown", "keydown", "scroll"];
  const quiet = () => {
    clearTimeout(timer);
    TOUCHES.forEach((kind) => removeEventListener(kind, onTouch));
  };
  const onTouch = () => quiet();
  const wait = () => {
    timer = setTimeout(show, SOON);
    TOUCHES.forEach((kind) => addEventListener(kind, onTouch, { passive: true }));
  };

  card.querySelector("[data-refer-card-dismiss]").addEventListener("click", () => { set(DONE, "done"); hide(); });
  const again = document.querySelector("[data-consent-open]");
  if (again) again.addEventListener("click", () => { if (shown) hide(); });
  // A page the browser drew ahead of a tap (the speculation rules in base.html) waits until it is opened.
  if (document.prerendering) document.addEventListener("prerenderingchange", wait, { once: true });
  else wait();
})();
