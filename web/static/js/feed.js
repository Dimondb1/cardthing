// The feed (web/feed.py). The page works without this: every item is a plain link, each row scrolls by itself and the
// search box is a plain form. This adds: the chosen game brought into the bar's view; an arrow at the end of each row
// while there is more to see, which scrolls the row on; the hints on each landing; the dock's arrows, the down one
// naming where it goes; and search by voice where the browser can listen. A type
// tile's list loading in under the tiles is browse.js's work (data-browse-link).
// No exclamation marks: the copy tests read script as page text.
(function () {
  var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // The game bar never opens scrolled past the chosen game.
  var chosen = document.querySelector(".feed-game[aria-current]");
  var bar = chosen && chosen.parentNode;
  if (bar && bar.scrollWidth > bar.clientWidth) {
    bar.scrollLeft = Math.max(0, chosen.offsetLeft - (bar.clientWidth - chosen.offsetWidth) / 2);
  }

  // The arrow at the end of a row: shown while the row has more to the right, hidden at its end. Set up again for
  // the rows browse.js brings in when a type tile's list, or the feed after it, takes the region's place.
  var arrows = function (scope) {
    Array.prototype.forEach.call(scope.querySelectorAll(".feed__scroller"), function (box) {
      var row = box.querySelector(".feed__row");
      var more = box.querySelector(".feed__more");
      if (!row || !more || box.hasAttribute("data-arrow")) return;
      box.setAttribute("data-arrow", "");
      var update = function () { more.hidden = row.scrollWidth - row.clientWidth - row.scrollLeft <= 4; };
      more.addEventListener("click", function () {
        row.scrollBy({ left: Math.max(row.clientWidth * 0.8, 1), behavior: reduced ? "auto" : "smooth" });
      });
      row.addEventListener("scroll", update, { passive: true });
      window.addEventListener("resize", update);
      update();
    });
  };
  arrows(document);

  // The row of types never opens with the chosen type out of view. A search whose words name a type ("delta reign
  // booster box") opens with it chosen, and its tile may sit past the edge of a phone. A tile tapped is in view
  // already, so the row is left where the shopper had it.
  var chosenType = function (scope) {
    Array.prototype.forEach.call(scope.querySelectorAll(".feed__tiles"), function (row) {
      var link = row.querySelector(".feed-tile__link[aria-current]");
      if (!link || row.scrollWidth <= row.clientWidth) return;
      var edge = row.getBoundingClientRect();
      var tile = link.getBoundingClientRect();
      if (tile.left < edge.left || tile.right > edge.right) {
        row.scrollLeft += (tile.left + tile.width / 2) - (edge.left + edge.width / 2);
      }
    });
  };
  chosenType(document);
  document.addEventListener("ripraptor:content", function (event) {
    if (event.detail && event.detail.querySelectorAll) { arrows(event.detail); chosenType(event.detail); }
  });

  // A type tile or a set chip tapped: while browse.js fetches the list, the tile takes its ring (a chip its own,
  // below), the rails go and a sketch of the list waits under the tiles with the type's or the set's name, so the tap
  // is seen to land at once, however long the list takes to come. The list itself takes the sketch's place.
  document.addEventListener("ripraptor:loading", function (event) {
    var link = event.detail && event.detail.source;
    var feed = link && link.closest && link.closest(".feed");
    if (!link || !feed || link.hasAttribute("aria-current")) return;
    var tile = link.classList.contains("feed-tile__link");
    var chip = link.classList.contains("chip") && link.closest(".feed-sets");
    if (!tile && !chip) return;
    var tiles = feed.querySelector(".feed__tiles");
    if (tile) {
      Array.prototype.forEach.call(feed.querySelectorAll(".feed-tile__link[aria-current]"), function (other) {
        other.removeAttribute("aria-current");
      });
      link.setAttribute("aria-current", "page");
    }
    feed.classList.add("feed--filtered");
    Array.prototype.forEach.call(feed.querySelectorAll(".feed__title, .feed__sub, .feed__rail, .feed-sketch, script"), function (gone) {
      gone.remove();
    });
    var named = tile ? link.querySelector(".feed-tile__label") : link.firstChild;
    var label = ((named && named.textContent) || link.textContent).trim();
    var sketch = document.createElement("section");
    sketch.className = "feed-sketch";
    sketch.setAttribute("aria-busy", "true");
    var title = document.createElement("h2");
    title.className = "feed-sketch__title";
    title.textContent = label;
    var status = document.createElement("p");
    status.className = "feed-sketch__status";
    status.textContent = (tiles && tiles.getAttribute("data-loading")) || "";
    var grid = document.createElement("div");
    grid.className = "feed-sketch__grid";
    grid.setAttribute("aria-hidden", "true");
    for (var i = 0; i < 4; i += 1) grid.appendChild(document.createElement("span"));
    sketch.appendChild(title);
    sketch.appendChild(status);
    sketch.appendChild(grid);
    feed.appendChild(sketch);
    // The rest of the old page (its heading, tabs and list) is the old list: out of sight until the new one comes.
    var region = feed.parentNode;
    Array.prototype.forEach.call(region ? region.children : [], function (part) {
      if (part !== feed && !part.matches("script, [hidden]")) part.classList.add("is-leaving");
    });
  });

  // The hints, on every landing (the owner, 9 Nov 2026: "every time I land on the homepage, I need to see them. They
  // can go ... I don't need to see them after that"): the home page's Pick by game by the bar, then Pick by type by the
  // tiles; a game's page's Pick a set by its row of sets, then Or pick a type by the tiles; and, once a set is picked,
  // Now pick a type by the tiles. Each is on for a moment and gone while the items it points at light up one after
  // another, left to right. Any tap, scroll or key once they are showing ends them early: the visitor is already going.
  // The home page's last hint points up at Find with Rip in the header (the owner, 14 Nov 2026: "a little tiny text
  // box saying, need help with your shopping, or just want to ask a question, ask Rip, and it will just point towards
  // the button at the top"); it stays longer, having more to read (data-hint-hold).
  // A game's page in the compact layout has its own pair (the owner, 17 Nov 2026): Pick a set under its heading as the
  // sets light, then Or see all products under that link as it lights. So has a list nobody has narrowed yet (All
  // products, the same day): Pick a type under the types as they light, then the switches' line as each lights.
  var TARGETS = { games: ".feed-game__pill", types: ".feed-tile__well", sets: ".feed-sets .feed-filters__row > .chip",
                  rip: ".masthead__find", "cx-sets": ".cx-sets .cx-set", "cx-all": ".cx-section__head .cx-section__all",
                  "cx-types": ".cx-tiles .feed-tile__well", "cx-tools": ".cx-tools .toggle" };
  // What a hint sits beside on a wide screen: the last of those items, or for the sets the row's last thing, All sets,
  // and for a list's types the whole last tile, whose name sits beside its picture.
  var BESIDE = { sets: ".feed-sets .feed-filters__row > *", "cx-types": ".cx-tiles .feed-tile__link" };
  var targetOf = function (hint) {
    for (var name in TARGETS) { if (hint.classList.contains("feed-hint--" + name)) return TARGETS[name]; }
    return "";
  };
  var besideOf = function (hint) {
    for (var name in BESIDE) { if (hint.classList.contains("feed-hint--" + name)) return BESIDE[name]; }
    return targetOf(hint);
  };
  var hintsOver = false;
  var afterHints = [];   // waiting for the hints to be over: the dock's arrow shares their spot
  var whenHintsOver = function (fn) { if (hintsOver) fn(); else afterHints.push(fn); };
  var runHints = function (hints, onEnd) {
    var timers = [];
    var ended = false;
    // On a wide screen the bar, the sets and the tiles sit at the left with room beside them, so each hint goes to
    // the right of the last item, vertically centred on it, with its caret pointing left; on a phone the stylesheet
    // places them.
    if (window.matchMedia && window.matchMedia("(min-width: 48rem)").matches) {
      Array.prototype.forEach.call(hints, function (hint) {
        if (hint.classList.contains("feed-hint--rip")) return;   // always under its button
        var within = hint.closest(".feed-dock, .feed-sets, .feed__scroller");
        var beside = besideOf(hint);
        var items = within ? within.querySelectorAll(beside) : [];
        var last = items[items.length - 1];
        if (!last) return;
        var box = within.getBoundingClientRect();
        var edge = last.getBoundingClientRect();
        // A row that runs on past the screen's edge, or leaves no room for the whole label beside it, keeps its hint
        // under it, where it can be seen. The label is measured while still see-through (it shows by opacity).
        var hidden = hint.hidden;
        hint.hidden = false;
        var width = hint.getBoundingClientRect().width;
        hint.hidden = hidden;
        if (edge.right + 12 + width > Math.min(box.right, window.innerWidth)) return;
        hint.classList.add("feed-hint--side");
        hint.style.left = Math.round(edge.right - box.left + 12) + "px";
        hint.style.top = Math.round(edge.top - box.top + edge.height / 2) + "px";
      });
    }
    var show = function (hint) { hint.hidden = false; hint.getBoundingClientRect(); hint.classList.add("is-on"); };
    var hide = function (hint) { hint.classList.remove("is-on"); timers.push(setTimeout(function () { hint.hidden = true; }, reduced ? 0 : 260)); };
    var end = function () {
      if (ended) return;
      ended = true;
      timers.forEach(clearTimeout);
      Array.prototype.forEach.call(document.querySelectorAll(".is-lit"), function (item) { item.classList.remove("is-lit"); });
      Array.prototype.forEach.call(hints, function (hint) { if (!hint.hidden) hide(hint); });
      ["pointerdown", "scroll", "keydown"].forEach(function (name) { window.removeEventListener(name, end, true); });
      if (onEnd) onEnd();
    };
    var at = function (ms, fn) { timers.push(setTimeout(fn, ms)); };
    // The fairy's pass: as a hint shows, the items it points at light up one after another, left to right.
    // A hint may keep what it points at lit longer (data-hint-glow, in ms): a single link, so it is seen with its words.
    var pass = function (selector, glow) {
      if (reduced || !selector) return;
      Array.prototype.forEach.call(document.querySelectorAll(selector), function (item, i) {
        at(i * 110, function () { item.classList.add("is-lit"); });
        at(i * 110 + (glow || 520), function () { item.classList.remove("is-lit"); });
      });
    };
    var start = 700;
    Array.prototype.forEach.call(hints, function (hint) {
      var hold = parseInt(hint.getAttribute("data-hint-hold"), 10) || 2200;
      at(start, function () { show(hint); pass(targetOf(hint), parseInt(hint.getAttribute("data-hint-glow"), 10)); });
      at(start + hold, function () { hide(hint); });
      start += hold + 400;
    });
    at(start, end);
    // Listened for from the first hint on, not from the page's load: the browser's own scroll as it settles (the
    // address bar, a restored position) must not end them before they start.
    at(650, function () {
      ["pointerdown", "scroll", "keydown"].forEach(function (name) { window.addEventListener(name, end, true); });
    });
  };
  // In the page's order, but a hint marked data-hint-last (Ask Rip's, in the header) after the others.
  var landing = Array.prototype.slice.call(document.querySelectorAll(".feed-hint"));
  landing = landing.filter(function (hint) { return !hint.hasAttribute("data-hint-last"); })
    .concat(landing.filter(function (hint) { return hint.hasAttribute("data-hint-last"); }));
  var overNow = function () {
    if (hintsOver) return;
    hintsOver = true;
    afterHints.splice(0).forEach(function (fn) { fn(); });
  };
  // A first visit has the cookie card over the foot of the screen, where the game bar is: the hints wait for its
  // answer and the page's return to the top (analytics.js), then show. Moving on before answering skips them.
  var asking = function () {
    var card = document.querySelector("[data-consent]");
    return Boolean(card && !card.hidden);
  };
  var whenTop = function (fn) {
    var waited = 0;
    var check = function () {
      if (window.scrollY <= 1 || waited >= 1500) { fn(); return; }
      waited += 100;
      setTimeout(check, 100);
    };
    check();
  };
  var land = function () {
    if (!asking()) { runHints(landing, overNow); return; }
    var skip = function () {
      document.removeEventListener("ripraptor:consent", answered);
      ["pointerdown", "keydown"].forEach(function (name) { window.removeEventListener(name, moved, true); });
      overNow();
    };
    var moved = function (event) {
      if (event.target && event.target.closest && event.target.closest("[data-consent]")) return;
      skip();
    };
    var answered = function () {
      ["pointerdown", "keydown"].forEach(function (name) { window.removeEventListener(name, moved, true); });
      whenTop(function () { runHints(landing, overNow); });
    };
    document.addEventListener("ripraptor:consent", answered, { once: true });
    ["pointerdown", "keydown"].forEach(function (name) { window.addEventListener(name, moved, true); });
  };
  // analytics.js comes first in the page, so the cookie card is up by now if it is coming.
  if (landing.length) land();
  else overNow();
  // A set picked brings its list in place (browse.js): the tiles' Now pick a type, with their pass.
  document.addEventListener("ripraptor:content", function (event) {
    var fresh = event.detail;
    var next = fresh && fresh.querySelectorAll ? fresh.querySelectorAll(".feed-hint--next") : [];
    if (next.length) runHints(next);
  });
  // A set chip tapped is seen to land at once, before its list comes.
  document.addEventListener("ripraptor:loading", function (event) {
    var link = event.detail && event.detail.source;
    if (link && link.closest && link.closest(".feed-sets") && link.classList.contains("chip")) link.classList.add("is-picking");
  });

  // The Set picker's find box on a type's list of a game (views.game_detail): shown only here, where there is script
  // to work it, it narrows the sets as you type. Set up again for a list browse.js brings in.
  var finders = function (scope) {
    Array.prototype.forEach.call(scope.querySelectorAll("[data-set-find]"), function (box) { box.hidden = false; });
  };
  finders(document);
  document.addEventListener("ripraptor:content", function (event) {
    if (event.detail && event.detail.querySelectorAll) finders(event.detail);
  });
  document.addEventListener("input", function (event) {
    var box = event.target;
    if (!box || !box.matches || !box.matches("[data-set-find]")) return;
    var words = box.value.trim().toLowerCase();
    Array.prototype.forEach.call(box.parentNode.querySelectorAll("li"), function (item) {
      item.hidden = Boolean(words) && item.textContent.toLowerCase().indexOf(words) === -1;
    });
  });

  // The arrows on the dock's edge, on a phone, where the dock is fixed: down takes the page to the next heading
  // while there is one below, up to the heading before, or the top. The down one began as a hint that there is more
  // under the first screen (the owner, 5 Nov 2026) and still bobs until the page first moves; the owner, 6 Nov 2026:
  // "the little down arrow when pressed should pop the user down to the next heading and then maybe an up one to pop
  // them back up". Both go while the search box has the keyboard up. In its own scope: the hints above share this
  // function's variables, and a second "show" would take theirs.
  (function () {
    var cues = document.querySelector(".feed-dock__cues");
    var dock = cues && cues.closest(".feed-dock");
    if (!cues || !dock || getComputedStyle(dock).position !== "fixed") return;
    var up = cues.querySelector(".feed-dock__cue--up");
    var down = cues.querySelector(".feed-dock__cue--down");
    // The down arrow names where it goes (the owner, 9 Nov 2026): the next heading's words beside the arrow, read
    // out after the arrow's own, and a soft fade as they change.
    var where = down.querySelector(".feed-dock__where");
    var said = down.getAttribute("data-label") || down.getAttribute("aria-label") || "";
    var named = "";
    var name = function (heading) {
      var words = heading ? heading.textContent.replace(/\s+/g, " ").trim() : "";
      if (!where || words === named) return;
      named = words;
      where.textContent = words;
      down.setAttribute("aria-label", words ? said + ": " + words : said);
      where.classList.remove("is-new");
      void where.offsetWidth;
      where.classList.add("is-new");
    };
    var margin = 16;    // a heading lands this far under the top of the screen
    var stops = function () {
      // Every section heading on the page a reader can see, in order; the feed's own title is read out but not shown.
      // Not a product card's name: the arrow goes section to section, not product to product down a list.
      // Not Partners either (the owner, 9 Nov 2026: "Down arrow doesn't need to go to partners section").
      return Array.prototype.filter.call(document.querySelectorAll("main h1, main h2"), function (heading) {
        return heading.offsetHeight > 4 && !heading.closest("[hidden], .card, .partners");
      });
    };
    var placeOf = function (heading) { return heading.getBoundingClientRect().top + window.scrollY - margin; };
    // The next heading not yet in the top part of the screen: one already in plain view is not where a tap goes.
    var next = function () {
      var here = window.scrollY + margin + window.innerHeight * 0.4;
      return stops().filter(function (heading) { return placeOf(heading) > here; })[0] || null;
    };
    var previous = function () {
      var here = window.scrollY - margin;
      var before = stops().filter(function (heading) { return placeOf(heading) < here; });
      return before.length ? before[before.length - 1] : null;
    };
    var quiet = false;   // the search box has the keyboard up
    var showCues = function () {
      var below = next();
      // The page can only move as far as its foot: a heading nearer than that still counts while it is out of sight.
      var limit = document.documentElement.scrollHeight - window.innerHeight;
      down.hidden = quiet || !below || Math.min(placeOf(below), limit) <= window.scrollY + 1;
      if (!down.hidden) name(below);
      up.hidden = quiet || window.scrollY <= margin;
    };
    var settled = function () {
      down.classList.remove("is-new");
      window.removeEventListener("scroll", settled);
    };
    var go = function (heading) {
      var where = heading ? Math.max(0, placeOf(heading)) : 0;
      window.scrollTo({ top: where, behavior: reduced ? "auto" : "smooth" });
    };
    down.addEventListener("click", function () { settled(); go(next()); });
    up.addEventListener("click", function () { go(previous()); });
    dock.addEventListener("focusin", function (event) {
      if (event.target && event.target.matches && event.target.matches("input")) { quiet = true; showCues(); }
    });
    dock.addEventListener("focusout", function (event) {
      if (event.target && event.target.matches && event.target.matches("input")) { quiet = false; showCues(); }
    });
    window.addEventListener("resize", showCues);
    // After the hints, if they are showing: Pick by game sits on the same spot of the dock's edge. A list brought in
    // place (browse.js) has headings of its own.
    whenHintsOver(function () {
      if (window.scrollY <= margin) down.classList.add("is-new");
      showCues();
      window.addEventListener("scroll", showCues, { passive: true });
      window.addEventListener("scroll", settled, { passive: true });
      document.addEventListener("ripraptor:content", function () { setTimeout(showCues, 0); });
    });
  })();

  // A desktop screen's row of games is fitted by games-fit.js, inlined after the row so it is laid out before the
  // page is first drawn.

  // Today's best deals in a desktop grid (compact_strip.html): two full rows, however many columns the width gives,
  // from the deals the page carries beyond the ten it shows without this file (data-extra). Fewer than two rows' worth:
  // one full row, or every one when they do not fill a row. A phone's strip keeps its ten. The owner, 9 Dec 2026, of
  // seven across and three under: "missing deals for no reason leaving a gap".
  Array.prototype.forEach.call(document.querySelectorAll(".cx-strip__row"), function (row) {
    if (!row.querySelector("[data-extra]") || !window.ResizeObserver) return;
    var cards = Array.prototype.slice.call(row.children);
    var fill = function () {
      var style = getComputedStyle(row);
      var count = cards.length;
      if (style.display === "grid") {
        var columns = style.gridTemplateColumns.split(" ").filter(Boolean).length || 1;
        var rows = Math.min(2, Math.floor(cards.length / columns));
        count = rows ? rows * columns : cards.length;
      } else {
        count = cards.filter(function (card) { return !card.hasAttribute("data-extra"); }).length;
      }
      cards.forEach(function (card, index) { card.hidden = index >= count; });
    };
    // First run when the observer first reports, once the page is laid out anyway and before it is drawn: run here,
    // it made the browser lay the whole page out early to measure the row.
    new ResizeObserver(fill).observe(row);
  });

  // Show all under a game's newest sets (compact/game.html): the rest are fetched and added to the list after the ones
  // on screen, so nothing moves under the finger, and the address names the page with every set, so Back from a set
  // comes back to the whole list. The link stays a plain link: without script, or when the fetch fails, it opens that
  // page.
  document.addEventListener("click", function (event) {
    var link = event.target.closest && event.target.closest("a[data-every-set]");
    if (!link || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    var section = link.closest(".cx-section");
    var list = section && section.querySelector(".cx-sets");
    if (!list || !window.fetch || !window.DOMParser) return;
    event.preventDefault();
    if (link.getAttribute("aria-busy") === "true") return;
    link.setAttribute("aria-busy", "true");
    var address = link.href.split("#")[0];
    var placed = false;
    fetch(address, { credentials: "same-origin" })
      .then(function (response) {
        if (!response.ok) throw new Error(String(response.status));
        return response.text();
      })
      .then(function (html) {
        var page = new DOMParser().parseFromString(html, "text/html");
        var heading = page.getElementById(section.getAttribute("aria-labelledby") || "");
        var every = heading && heading.closest(".cx-section");
        var fresh = every && every.querySelector(".cx-sets");
        if (!fresh) throw new Error("no sets");
        var shown = {};
        Array.prototype.forEach.call(list.querySelectorAll("a.cx-set"), function (set) { shown[set.getAttribute("href")] = true; });
        var rows = [];
        Array.prototype.forEach.call(fresh.children, function (row) {
          var set = row.querySelector("a.cx-set");
          if (set && !shown[set.getAttribute("href")]) rows.push(document.importNode(row, true));
        });
        var added = document.createDocumentFragment();
        rows.forEach(function (row) { added.appendChild(row); });
        list.appendChild(added);
        placed = true;
        (link.closest(".dt-more") || link).remove();
        if (history.replaceState) history.replaceState(history.state, "", address);
        // The keyboard carries on from the first set brought in, where the link was.
        var next = rows.length && rows[0].querySelector("a.cx-set");
        if (next) next.focus({ preventScroll: true });
        document.dispatchEvent(new CustomEvent("ripraptor:content", { detail: list }));
      })
      // Not fetched: the page with every set, loaded whole. Once the sets are in, a later step that fails leaves
      // them be.
      .catch(function () { if (!placed) location.assign(link.href); });
  });

})();
