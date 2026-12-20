// Filters, quick filters and Clear filters on game, set and search pages change the list in place. Each is a
// plain link or a GET form, so without this file (or when a fetch fails) it loads the page it names. With it,
// that page is fetched and its results (the part of the page under data-browse) take the place of the ones on
// screen, under a short cross-fade where the browser has view transitions and motion is not reduced: nothing
// scrolls away, the folded panel stays open, the address follows and Back goes through the lists seen. The
// scripts that enhance the list hear ripraptor:content (images, Save links, the filter form, the feed's rows) and
// ripraptor:page (the stock tabs) and set the new markup up. A part elsewhere on the page that follows the list (the
// Black Friday pages' table of figures) is marked data-browse-also with an id, and is swapped for the fetched
// page's part of the same id at the same moment. Nothing here is required.
(() => {
  const OPEN = "rr-filters-open";   // the folded panel, kept open across a full load of the same page
  let root = document.querySelector("[data-browse]");
  if (!root) return;

  // A page loaded in full (no fetch, or one that failed) opens the panel the change was made in, this once.
  const panel = () => root.querySelector("[data-filter-panel]");
  try {
    if (sessionStorage.getItem(OPEN) === location.pathname && panel()) panel().open = true;
    sessionStorage.removeItem(OPEN);
  } catch (e) { /* storage off */ }
  const remember = () => {
    try { if (panel() && panel().open) sessionStorage.setItem(OPEN, location.pathname); } catch (e) { /* storage off */ }
  };

  if (!("fetch" in window) || !("DOMParser" in window) || !history.pushState || !("AbortController" in window)) return;
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  let controller = null;

  // A list on its way (the owner, 20 Dec 2026: "the results should show that they are responding/loading somehow until
  // its search is complete"): a thin bar along the top of the screen (site.css .list-progress) starts at once, creeps
  // on while the list is fetched and fills as it lands. A second choice before the first lands carries it on. Under
  // reduced motion it stands full width, still, until the list is in.
  const bar = document.createElement("div");
  bar.className = "list-progress";
  bar.setAttribute("aria-hidden", "true");
  document.body.append(bar);
  let creeping = 0;
  let resting = 0;
  let done = 0;
  const reach = (value) => {
    done = value;
    bar.style.setProperty("--list-done", String(value));
  };
  function started() {
    clearTimeout(resting);
    bar.classList.add("is-on");
    if (creeping) return;
    if (reduce.matches) {
      reach(1);
      creeping = -1;
      return;
    }
    reach(Math.max(done, 0.15));
    creeping = setInterval(() => reach(done + (0.9 - done) * 0.12), 400);
  }
  function stopped(filled) {
    if (creeping > 0) clearInterval(creeping);
    creeping = 0;
    clearTimeout(resting);
    if (filled) reach(1);
    resting = setTimeout(() => {
      bar.classList.remove("is-on");
      resting = setTimeout(() => reach(0), 340);
    }, filled ? 220 : 0);
  }
  // The list the page opened with is an entry Back can return to, as every list after it is.
  history.replaceState({ ...(history.state || {}), browse: true }, "", location.href);

  // The address a filter form names: the page's, with its choices as the browser itself would send them.
  const target = (form) => {
    const url = new URL(form.getAttribute("action") || location.pathname, location.href);
    url.search = new URLSearchParams(new FormData(form)).toString();
    return url;
  };

  // The newest choice wins (a test of the site, 15 Dec 2026: "second change before landing is lost, dropdown,
  // header, URL and results disagree"). Each request has a number; only the newest may land, and its address goes
  // into the bar at the moment its list goes onto the page, never before. Once a request has fallen back to a full
  // page load, a later choice loads its own page in full too, taking that load's place.
  let newest = 0;
  let leaving = false;
  window.addEventListener("pageshow", () => {
    leaving = false;
    // Back to a page left while a list was loading in full: nothing is on its way now.
    if (creeping) stopped(false);
  });

  // The search box and games at the foot of a phone (the row under the header on a wide screen) sit outside the part
  // that is swapped, so the box keeps what is being typed in it. What they say of the list follows it: the game
  // marked, the game the box searches in and its hint (a test of the site, 15 Dec 2026: "Clear filters leaves
  // Pokemon chip selected beside All").
  function dock(page) {
    const mine = document.querySelector(".feed-dock");
    const theirs = page && page.querySelector(".feed-dock");
    if (!mine || !theirs) return;
    const games = Array.from(mine.querySelectorAll(".feed-games a.feed-game[href]"));
    const marked = Array.from(theirs.querySelectorAll(".feed-games a.feed-game[href]"));
    if (games.length === marked.length) {
      games.forEach((link, i) => {
        const now = marked[i].getAttribute("aria-current");
        if (now) link.setAttribute("aria-current", now); else link.removeAttribute("aria-current");
      });
    }
    const form = mine.querySelector("form.feed-search");
    const other = theirs.querySelector("form.feed-search");
    if (!form || !other) return;
    const box = form.querySelector('input[name="q"]');
    const hint = other.querySelector('input[name="q"]');
    if (box && hint) {
      box.placeholder = hint.placeholder;
      const label = form.querySelector(`label[for="${box.id}"]`);
      if (label) label.textContent = hint.placeholder;
      const glide = form.querySelector(".hint-glide span");
      if (glide) glide.textContent = hint.placeholder;
    }
    const game = other.querySelector('input[type="hidden"][name="game"]');
    let held = form.querySelector('input[type="hidden"][name="game"]');
    if (game && !held) {
      held = document.createElement("input");
      held.type = "hidden";
      held.name = "game";
      form.append(held);
    }
    if (game) held.value = game.value; else if (held) held.remove();
  }

  function show(fresh, title, page, landed, turn) {
    const open = !!(panel() && panel().open);
    const focused = document.activeElement && document.activeElement.id;
    const apply = () => {
      if (turn !== newest) return;   // a newer choice was made while this one was being put on the page
      if (landed) history.pushState({ browse: true }, "", landed);
      const details = fresh.querySelector("[data-filter-panel]");
      if (details) details.open = open;
      root.replaceWith(fresh);
      root = fresh;
      document.querySelectorAll("[data-browse-also][id]").forEach((part) => {
        const again = page && page.getElementById(part.id);
        if (again) part.replaceWith(again);
      });
      dock(page);
      if (title) document.title = title;
      // The select that was changed keeps the focus, so the next choice is a keypress away.
      const again = focused && document.getElementById(focused);
      if (again && typeof again.focus === "function") again.focus({ preventScroll: true });
      document.dispatchEvent(new CustomEvent("ripraptor:content", { detail: fresh }));
      document.dispatchEvent(new CustomEvent("ripraptor:page", { detail: fresh }));
    };
    if (typeof document.startViewTransition === "function" && !reduce.matches) document.startViewTransition(apply);
    else apply();
  }

  function load(url, push, source) {
    if (controller) controller.abort();
    newest += 1;
    const turn = newest;
    if (leaving) {
      // A full page load is already on its way for an earlier choice: this one's page takes its place.
      location.assign(url);
      return;
    }
    controller = new AbortController();
    const { signal } = controller;
    root.setAttribute("aria-busy", "true");
    started();
    // What asked for the page, for a script that shows something while it comes (feed.js: a type tile's list).
    document.dispatchEvent(new CustomEvent("ripraptor:loading", { detail: { url, source: source || null } }));
    // Only the list's parts, not the whole page (web/browse_part.py): a fifth of the bytes, quicker to parse.
    fetch(url, { credentials: "same-origin", signal, headers: { "X-Browse-Part": "list" } })
      .then((response) => {
        if (!response.ok) throw new Error(String(response.status));
        return response.text().then((html) => [html, response.url || url]);
      })
      .then(([html, landed]) => {
        if (turn !== newest) return;
        const page = new DOMParser().parseFromString(html, "text/html");
        const fresh = page.querySelector("[data-browse]");
        if (!fresh) throw new Error("no list");
        show(fresh, page.title, page, push ? landed : "", turn);
      })
      .catch((error) => {
        if (error.name === "AbortError" || turn !== newest) return;
        // Not fetched: the page the form or link named, loaded in full as it would have been.
        remember();
        leaving = true;
        location.assign(url);
      })
      .finally(() => {
        if (turn !== newest || signal.aborted) return;
        root.removeAttribute("aria-busy");
        // A list that fell back to a full page load keeps its bar going until that page comes.
        if (!leaving) stopped(true);
      });
  }

  // A change in the filter form (site.js submits it) fetches the page it names instead.
  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (event.defaultPrevented || !root.contains(form) || !form.matches("form[data-autosubmit]")) return;
    if ((form.getAttribute("method") || "get").toLowerCase() !== "get") return;
    event.preventDefault();
    load(target(form).href, true);
  });

  // So does a link to this page with other choices: a quick filter, Clear filters, the link under an empty
  // list. Another page's link, a page of results (the top of a new page should be in view) and a link the
  // stock tabs or Save already took are left alone. A link marked data-browse-link (the new home page's type
  // tiles, which open the search page's list) is loaded in whatever page it names, so the list lands under
  // the tiles and Back brings the feed.
  document.addEventListener("click", (event) => {
    const link = event.target.closest && event.target.closest("a[href]");
    if (!link || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (!root.contains(link) || link.target || link.closest(".pagination")) return;
    const url = new URL(link.href, location.href);
    if (url.origin !== location.origin || url.hash || url.href === location.href) return;
    if (!link.hasAttribute("data-browse-link") && url.pathname !== location.pathname) return;
    event.preventDefault();
    load(url.href, true, link);
  });

  // Back and Forward move through the lists seen, fetched again so the prices are the page's own.
  window.addEventListener("popstate", (event) => {
    if (event.state && event.state.browse) load(location.href, false);
  });
})();
