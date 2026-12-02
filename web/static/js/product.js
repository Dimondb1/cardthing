// Product page: "Reload prices" fetches the listings we hold now and updates
// the numbers in place. It does not ask the shops; the hourly import and the
// ten-minute stock watcher do that. The icon turns once; prices that changed slide to the
// new value, green if lower, red if higher.

// Compare prices: a plain link to the price list's heading, so it works without this file. Here it glides there
// (or jumps, when the visitor asks for less motion), lands the heading clear of anything stuck to the top of the
// screen, and moves keyboard focus to it so the next Tab goes through the shops.
(() => {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  // Anything fixed or sticky at the top of the screen, measured when it matters: the heading's scroll margin allows for it.
  const stuckHeight = () => {
    let height = 0;
    document.querySelectorAll(".masthead, .stock-tabs").forEach((el) => {
      const position = getComputedStyle(el).position;
      if (position === "fixed" || position === "sticky") height = Math.max(height, el.getBoundingClientRect().bottom);
    });
    return Math.max(0, Math.round(height));
  };
  document.querySelectorAll("a[data-jump]").forEach((link) => {
    link.addEventListener("click", (event) => {
      const target = document.getElementById(decodeURIComponent(link.hash.slice(1)));
      if (!target) return;
      event.preventDefault();
      document.documentElement.style.setProperty("--sticky-top", `${stuckHeight()}px`);
      target.scrollIntoView({ behavior: reduce.matches ? "auto" : "smooth", block: "start" });
      target.focus({ preventScroll: true });
    });
  });
})();

// The buy bar at the foot of a phone's screen: shown while neither the price box's Compare prices button nor the price
// list is on screen (the part under the bar does not count), so the price and both buttons are always a tap away.
// Without this file the bar is always shown (the noscript rule in the page).
(() => {
  const bar = document.querySelector("[data-buy-bar]");
  if (!bar) return;
  const watched = [".compare-jump", ".offers-section"].map((selector) => document.querySelector(selector)).filter(Boolean);
  if (!watched.length || !("IntersectionObserver" in window)) {
    bar.classList.add("is-shown");
    return;
  }
  const onScreen = new Map();
  const observer = new IntersectionObserver((entries) => {
    entries.forEach((entry) => onScreen.set(entry.target, entry.isIntersecting));
    bar.classList.toggle("is-shown", ![...onScreen.values()].some(Boolean));
  }, { rootMargin: `0px 0px -${bar.offsetHeight}px 0px` });
  watched.forEach((el) => observer.observe(el));
})();

(() => {
  const button = document.querySelector("[data-refresh]");
  if (!button) return;
  const status = document.querySelector("[data-refresh-status]");
  const icon = button.querySelector(".icon");
  let busy = false;
  let hideTimer = null;

  const say = (text, isError) => {
    status.textContent = text;
    status.classList.toggle("is-error", !!isError);
    status.classList.add("is-shown");
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => status.classList.remove("is-shown"), 2600);
  };

  const pence = (text) => Math.round(parseFloat(text.replace(/[^0-9.]/g, "")) * 100) || 0;

  const swap = (el, text) => {
    if (el.textContent.trim() === text) return;
    const direction = pence(text) < pence(el.textContent) ? "money--down" : "money--up";
    el.classList.remove("money--in", "money--down", "money--up");
    el.classList.add("money--out");
    el.addEventListener("animationend", () => {
      const inner = el.querySelector(".price") || el;
      inner.textContent = text;
      el.classList.remove("money--out");
      el.classList.add("money--in", direction);
    }, { once: true });
  };

  button.addEventListener("click", async () => {
    if (busy) return;
    busy = true;
    button.setAttribute("aria-busy", "true");
    button.classList.remove("refresh--done");
    try {
      const response = await fetch(button.dataset.refresh, { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(response.status);
      const data = await response.json();
      data.listings.forEach((row) => {
        const item = document.querySelector(`[data-listing="${row.id}"]`);
        if (item) {
          swap(item.querySelector("[data-total]"), row.total);
          const checked = item.querySelector("[data-checked]");
          if (checked) checked.textContent = row.checked;
        }
        // The price box's price and the buy bar's copy of it.
        document.querySelectorAll(`[data-price-for="${row.id}"]`).forEach((main) => swap(main, row.price));
        const note = document.querySelector(`[data-note-for="${row.id}"]`);
        if (note) swap(note, row.note);
        const line = document.querySelector(`[data-checked-for="${row.id}"]`);
        if (line) line.textContent = row.checked_line;
      });
      say(button.dataset.done, false);
    } catch (err) {
      say(button.dataset.failed, true);
    }
    button.removeAttribute("aria-busy");
    button.classList.add("refresh--done");
    busy = false;
  });
})();

// Track price and Share: links to the panels under them, which show by the address (#track, #share) without this
// file. Here each opens and closes in place without moving the page, and opening one closes the other. An address
// ending #track keeps that panel shown by :target, so closing is a class of its own.
(() => {
  const pairs = Array.from(document.querySelectorAll("[data-panel-open]"))
    .map((open) => [open, document.getElementById(open.getAttribute("aria-controls"))])
    .filter(([, box]) => box);
  if (!pairs.length) return;
  const shown = (box) => !box.classList.contains("is-closed") && (box.classList.contains("is-open") || location.hash === `#${box.id}`);
  const set = (open, box, on) => {
    box.classList.toggle("is-open", on);
    box.classList.toggle("is-closed", !on);
    open.setAttribute("aria-expanded", String(on));
  };
  pairs.forEach(([open, box]) => open.setAttribute("aria-expanded", String(shown(box))));
  pairs.forEach(([open, box]) => open.addEventListener("click", (event) => {
    event.preventDefault();
    const opening = !shown(box);
    pairs.forEach(([other, otherBox]) => { if (otherBox !== box && shown(otherBox)) set(other, otherBox, false); });
    set(open, box, opening);
    const field = box.querySelector("[data-panel-focus]");
    if (opening && field) field.focus();
  }));
})();

// Price check: a link to the price history, which without this file shows the same facts and chart further down.
// Here it opens the Price check sheet; Close, a tap on the shaded page or Escape closes it.
(() => {
  const sheet = document.querySelector("[data-fair-sheet]");
  const open = document.querySelector("[data-fair-open]");
  if (!sheet || !open || typeof sheet.showModal !== "function") return;
  open.setAttribute("aria-haspopup", "dialog");
  open.addEventListener("click", (event) => {
    event.preventDefault();
    sheet.showModal();
  });
  sheet.addEventListener("click", (event) => {
    if (event.target === sheet || event.target.closest("[data-fair-close]")) sheet.close();
  });
})();

// The set's chase cards as a small deck beside the name (chase_deck.html; the owner, 2 Dec 2026: "card images that
// can swiped through like a deck keep them small tap they expand and tap gain it makes them small"). A swipe moves the
// front card with the finger, by its transform alone, and past SWIPE it goes: left sends it to the back, right brings
// the last card to the front. A tap opens the front card large, grown from where it lies (the dialog); a tap on it, or
// Close, shrinks it back. Open, a swipe or the arrows go through the cards. The small pictures of the next card load as
// it nears the front, the large ones as a card is opened, with the next ready. Without this file the deck is a link to
// the list in Product details. With less motion asked for, nothing grows or flies: the cards change at once.
(() => {
  const deck = document.querySelector("[data-chase-deck]");
  const stack = deck && deck.querySelector("[data-chase-stack]");
  const view = deck && deck.querySelector("[data-chase-view]");
  if (!stack || !view || typeof view.showModal !== "function") return;
  const cards = [...deck.querySelectorAll("[data-chase-card]")];
  if (!cards.length) return;
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  const SWIPE = 40;        // pixels across before a card goes
  const TURN = 12;         // pixels dragged for each degree it turns
  const order = cards.slice();   // the front card first
  const frame = view.querySelector(".chase-view__frame");
  const big = view.querySelector("[data-chase-img]");
  const plain = view.querySelector("[data-chase-plain]");
  const words = (name) => view.querySelector(`[data-chase-${name}]`);

  const loadSmall = (card) => {
    const img = card && card.querySelector("img[data-src]");
    if (img) { img.src = img.dataset.src; img.removeAttribute("data-src"); }
  };
  const place = () => order.forEach((card, i) => {
    card.dataset.pos = i < 3 ? String(i) : "rest";
    if (i < 4) loadSmall(card);
  });
  const fill = () => {
    const card = order[0];
    if (card.dataset.picture) {
      big.src = card.dataset.picture;
      big.hidden = false;
      plain.hidden = true;
    } else {
      plain.textContent = card.dataset.name;
      plain.hidden = false;
      big.hidden = true;
    }
    big.alt = card.dataset.name;
    words("name").textContent = card.dataset.name;
    words("detail").textContent = card.dataset.detail || "";
    words("price").textContent = card.dataset.price;
    words("price").hidden = card.dataset.price === "";   // a Korean product's cards carry no price
    words("detail").hidden = (card.dataset.detail || "") === "";
    const count = words("count");
    count.textContent = (count.dataset.of || "").replace("{n}", cards.indexOf(card) + 1).replace("{total}", cards.length);
    [order[1], order[order.length - 1]].forEach((next) => {
      if (next && next.dataset.picture) new Image().src = next.dataset.picture;   // ready for the next turn
    });
  };
  const turn = (step) => {
    if (step > 0) order.push(order.shift());
    else order.unshift(order.pop());
    place();
    if (view.open) fill();
  };

  // A finger or a mouse on the deck or on the open card: a drag across is a swipe, anything less a tap.
  const swipeable = (area, moving, done) => {
    let start = null;
    let across = 0;
    let swiped = false;
    area.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      start = { x: event.clientX, y: event.clientY, id: event.pointerId };
      across = 0;
      swiped = false;
    });
    area.addEventListener("pointermove", (event) => {
      if (!start || event.pointerId !== start.id) return;
      across = event.clientX - start.x;
      if (!swiped && Math.abs(across) > 8 && Math.abs(across) > Math.abs(event.clientY - start.y)) {
        swiped = true;
        area.setPointerCapture(event.pointerId);
      }
      if (swiped && moving) moving(across);
    });
    const end = () => {
      if (!start) return;
      start = null;
      if (swiped) done(across);
    };
    area.addEventListener("pointerup", end);
    area.addEventListener("pointercancel", () => { if (start) { start = null; if (swiped) done(0); } });
    // The click a swipe ends with is not a tap.
    return () => { const was = swiped; swiped = false; return was; };
  };

  const dragged = swipeable(stack, (across) => {
    const front = order[0];
    front.classList.add("is-dragging");
    front.style.transform = `translateX(${across}px) rotate(${across / TURN}deg)`;
  }, (across) => {
    const front = order[0];
    front.classList.remove("is-dragging");
    front.style.transform = "";   // back to its place, or to its new one, by the deck's own transition
    if (Math.abs(across) > SWIPE) turn(across < 0 ? 1 : -1);
  });
  stack.addEventListener("click", (event) => {
    event.preventDefault();
    if (!dragged()) open();
  });
  // The browser's own drag of a picture or link would take the pointer from the swipe.
  [stack, view].forEach((area) => area.addEventListener("dragstart", (event) => event.preventDefault()));
  stack.addEventListener("keydown", (event) => {
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
      turn(event.key === "ArrowRight" ? 1 : -1);
    }
  });

  // From the front card's place in the deck to the open card's, as a transform: the one layout read is on a tap.
  const fromDeck = () => {
    const from = order[0].getBoundingClientRect();
    const to = frame.getBoundingClientRect();
    return `translate(${from.left - to.left}px, ${from.top - to.top}px) scale(${from.width / to.width})`;
  };
  const open = () => {
    fill();
    view.classList.remove("is-closing");
    view.showModal();
    if (reduce.matches) return;
    frame.style.transition = "none";
    frame.style.transform = fromDeck();
    frame.getBoundingClientRect();   // drawn at the deck before it grows
    frame.style.transition = "";
    frame.style.transform = "";
  };
  let closing = null;
  const close = () => {
    if (!view.open || closing) return;
    if (reduce.matches) { view.close(); return; }
    view.classList.add("is-closing");
    frame.style.transform = fromDeck();
    const finish = () => {
      clearTimeout(closing);
      closing = null;
      frame.removeEventListener("transitionend", finish);
      view.close();
      view.classList.remove("is-closing");
      frame.style.transform = "";
    };
    frame.addEventListener("transitionend", finish);
    closing = setTimeout(finish, 500);   // in case the transition never ends
  };

  const card = view.querySelector(".chase-view__card");
  const swipedOpen = swipeable(card, null, (across) => { if (Math.abs(across) > SWIPE) turn(across < 0 ? 1 : -1); });
  card.addEventListener("click", () => { if (!swipedOpen()) close(); });
  view.querySelectorAll("button[data-chase-close]").forEach((button) => button.addEventListener("click", close));
  view.querySelectorAll("[data-chase-step]").forEach((button) => {
    button.addEventListener("click", () => turn(Number(button.dataset.chaseStep)));
  });
  view.addEventListener("click", (event) => { if (event.target === view) close(); });   // the dimmed page around it
  view.addEventListener("cancel", (event) => { event.preventDefault(); close(); });   // Escape shrinks it back too
  view.addEventListener("keydown", (event) => {
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") turn(event.key === "ArrowRight" ? 1 : -1);
  });
})();
