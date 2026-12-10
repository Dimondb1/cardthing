// The Trustpilot review card: the owner, 7 Dec 2026, "we only want people who have clicked through to websites and
// possibly used ripraptor more than once to review. We need to avoid spam and review bombing". So it shows only to a
// visitor who went to a shop through RipRaptor (ripraptor.shop, the day of the first shop link, site.js) and has come
// back on a later day, and only once in this browser: once it has shown, tapped, dismissed or ignored, it never comes
// back. It asks everyone the same neutral question, with nothing offered, as Trustpilot's rules require.
// It comes up as a page opens, never once the visitor has touched the page, and never while another card is up.
// Nothing here talks to the server, and without JavaScript there is no card and no link.
(() => {
  const DONE = "ripraptor.review";   // "done" once the card has shown
  const SHOP = "ripraptor.shop";     // the day of the visitor's first shop link (site.js)
  const SOON = 300;   // milliseconds after the page opens: time for it to be drawn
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

  const template = document.querySelector("[data-review-card-template]");
  if (!template || get(DONE) === "done") return;
  // Read once, as the page opens: a shop visited today is asked about on another day, never the same one.
  const shopped = get(SHOP);
  if (!shopped || shopped >= today()) return;

  const other = () => document.querySelector(
    "[data-consent]:not([hidden]), [data-install]:not([hidden]), [data-refer-card]:not([hidden])");
  const onKey = (e) => { if (e.key === "Escape" && !e.defaultPrevented) hide(); };
  let card = null;
  let timer = 0;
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
    if (card || other() || document.hidden) return;   // another card is up: try again on a later page
    set(DONE, "done");
    card = template.content.firstElementChild.cloneNode(true);
    card.querySelector("[data-review-card-go]").addEventListener("click", hide);
    card.querySelector("[data-review-card-dismiss]").addEventListener("click", hide);
    template.after(card);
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

  const again = document.querySelector("[data-consent-open]");
  if (again) again.addEventListener("click", () => { if (card) hide(); });
  // A page the browser drew ahead of a tap (the speculation rules in base.html) waits until it is opened.
  if (document.prerendering) document.addEventListener("prerenderingchange", wait, { once: true });
  else wait();
})();
