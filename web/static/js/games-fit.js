// A desktop screen's row of games (feed_dock.html): All, the first five games and More. Where the row has room for
// more of the games More holds, they join it, as many as fit at their own width with every name whole, and More goes
// once none are left (the owner, 9 Dec 2026: "if they can be shown they should be").
// Inlined right after the row (inline_static), so it is laid out before the page is first drawn: every page opens with
// the row already as it will stay, never five games that then grow (the owner, the same day: "really clunky changes
// between games ... it quickly goes to 5 buttons and then back to more"). Each button's width is kept in this browser
// once the fonts are in (ripraptor.gamesFit), so the next page fits from those, not from a font still loading; the row
// is fitted again when the fonts arrive and whenever its width changes. Without script the row shows the first five
// and More.
(function () {
  var KEY = "ripraptor.gamesFit";
  var keyOf = function (item) { return item.getAttribute("href") || "more"; };
  Array.prototype.forEach.call(document.querySelectorAll(".compact-look .feed-games"), function (row) {
    var more = row.querySelector(".feed-games__more");
    var waiting = Array.prototype.filter.call(row.children, function (item) {
      return item.hasAttribute("data-later") && !item.hasAttribute("aria-current");
    });
    if (!more || !waiting.length) return;
    // Each button's own width: a copy of the row in one line, out of sight, every button in it.
    var measure = function () {
      var copy = row.cloneNode(true);
      copy.setAttribute("aria-hidden", "true");
      copy.style.cssText = "position:absolute;left:0;top:0;visibility:hidden;display:flex;width:max-content;";
      Array.prototype.forEach.call(copy.children, function (item) {
        item.removeAttribute("data-later");
        item.style.flex = "none";
      });
      row.parentNode.appendChild(copy);
      var found = new Map();
      Array.prototype.forEach.call(copy.children, function (item, index) {
        found.set(row.children[index], Math.ceil(item.getBoundingClientRect().width));
      });
      copy.remove();
      return found;
    };
    // The widths kept from an earlier page, when every button in this row has one.
    var kept = function () {
      try {
        var all = JSON.parse(localStorage.getItem(KEY)) || {};
        var found = new Map();
        for (var i = 0; i < row.children.length; i += 1) {
          var width = all[keyOf(row.children[i])];
          if (!width) return null;
          found.set(row.children[i], width);
        }
        return found;
      } catch (e) { return null; }
    };
    var keep = function (found) {
      try {
        var all = JSON.parse(localStorage.getItem(KEY)) || {};
        found.forEach(function (width, item) { all[keyOf(item)] = width; });
        localStorage.setItem(KEY, JSON.stringify(all));
      } catch (e) { /* storage blocked: each page measures for itself */ }
    };
    var least = function () {
      var size = getComputedStyle(document.documentElement);
      return parseFloat(size.getPropertyValue("--desk-game")) * parseFloat(size.fontSize) || 0;
    };
    var widths = null;
    var fit = function () {
      var style = getComputedStyle(row);
      if (style.display !== "grid" || more.open) return;   // a phone's bar scrolls; an open More shows them all
      if (!widths) widths = kept() || measure();
      var gap = parseFloat(style.columnGap) || 0;
      var shown = Array.prototype.filter.call(row.children, function (item) {
        return item !== more && waiting.indexOf(item) < 0;
      });
      // The most of the waiting games that fit, in their order, each column as wide as the widest button in the row.
      var take = waiting.length;
      for (; take >= 0; take -= 1) {
        var items = shown.concat(waiting.slice(0, take), take < waiting.length ? [more] : []);
        var widest = Math.max(least(), Math.max.apply(null, items.map(function (item) { return widths.get(item) || 0; })));
        if ((row.clientWidth - gap * (items.length - 1)) / items.length >= widest) break;
      }
      take = Math.max(take, 0);
      waiting.forEach(function (item, index) {
        if (index < take) item.removeAttribute("data-later"); else item.setAttribute("data-later", "");
      });
      more.hidden = take === waiting.length;
    };
    fit();   // now, before the first paint
    var settle = function () {
      if (getComputedStyle(row).display === "grid") {
        widths = measure();
        keep(widths);
      }
      fit();
      if (window.ResizeObserver) new ResizeObserver(fit).observe(row);
    };
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(settle); else settle();
  });
})();
