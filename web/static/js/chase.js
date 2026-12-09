// The set's chase cards as a small deck beside a product's name, or in a set's banner (chase_deck.html; the owner,
// 2 Dec 2026: "card images that can swiped through like a deck keep them small tap they expand and tap gain it makes
// them small"; 9 Dec 2026, of the room beside a set's name: "Chase cards could go here"). A swipe moves the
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
