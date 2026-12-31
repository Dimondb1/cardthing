// Progressive enhancement only. Every page works without this file.

// Apply filters as soon as one changes. The "Show results" button is kept
// for visitors without JavaScript.
// A press of a Compare prices link (data-compare: the product page's button, a card's "Compare N shops", a row
// card) is counted on our own server beside the clicks to shops, so the dashboard can tell Buy now, Compare
// prices and a shop's row apart. Nothing about the visitor is sent: where the link was and on which page.
document.addEventListener("click", (event) => {
  const link = event.target.closest && event.target.closest("[data-compare]");
  const { note, page } = document.body.dataset;
  if (!link || !note || !page) return;
  const query = new URLSearchParams({ what: "compare", where: link.dataset.compare, page });
  try { fetch(`${note}?${query}`, { keepalive: true }).catch(() => {}); } catch (e) { /* nothing to do */ }
});

// Each page view reports in once, when it is shown, with only the page's address (and a search page's token for
// its search): the visitor's browser runs
// pages, so the dashboard counts them as a person (scanners and scripts that only fetch pages never report in),
// and can show which page people are on now. A page the browser fetched or rendered ahead of a tap (the speculation
// rules in base.html) was not counted when fetched, so its report counts the view too: the dashboard counts visits,
// not the browser's guesses.
{
  const entry = performance.getEntriesByType && performance.getEntriesByType("navigation")[0];
  const ahead = document.prerendering || (entry && entry.deliveryType === "navigational-prefetch");
  const { note, noteSearch } = document.body.dataset;
  if (note) {
    const what = ahead ? "view" : "here";
    // A search page sends back the token for its search, which is counted then: a script that only fetches it is not.
    const search = noteSearch ? `&search=${encodeURIComponent(noteSearch)}` : "";
    const report = () => { try { fetch(`${note}?what=${what}&path=${encodeURIComponent(location.pathname)}${search}`, { keepalive: true }).catch(() => {}); } catch (e) { /* nothing to do */ } };
    if (document.prerendering) document.addEventListener("prerenderingchange", report, { once: true });
    else report();
  }
}

// A search box's hint, where the box is too narrow to show it whole ("Search by product, set or", "Search any
// produc"): it runs past, from its start to its end and round again after a rest at its start, so every word can be
// read (the owner, 23 Nov 2026: "make the message scroll so you can read it"; 2 Dec 2026, of every box: "it's always
// cut off. Sort it out"). Laid over the box (.hint-glide), shown while it is empty and never over what is typed or
// heard; the box keeps its own hint for screen readers. Its pace is --glide-speed, so a longer hint takes longer, and
// its type is the box's own. Not with reduced motion: the hint then ends in an ellipsis, as without script.
{
  const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const speed = () => parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--glide-speed")) || 45;
  const REST = 0.18;   // the share of each run spent resting at the start (hint-run in site.css)
  const wire = (glide) => {
    const form = glide.parentElement;
    const field = form.querySelector("input[type=search]");
    const run = glide.firstElementChild;
    if (!field || !run || reduced) return;
    const words = run.textContent;
    run.textContent = "";
    const copy = () => { const part = document.createElement("span"); part.textContent = words; run.appendChild(part); return part; };
    const first = copy();
    const fit = () => {
      const style = getComputedStyle(field);
      const px = (name) => parseFloat(style[name]) || 0;
      // From the box's outline: Chrome gives a search box's clientWidth without its padding.
      const left = px("borderLeftWidth") + px("paddingLeft");
      const room = field.getBoundingClientRect().width - left - px("paddingRight") - px("borderRightWidth");
      const off = () => { glide.hidden = true; form.classList.remove("has-glide"); };
      if (!field.offsetParent || room <= 0) { off(); return; }
      ["fontFamily", "fontSize", "fontWeight", "letterSpacing"].forEach((name) => { glide.style[name] = style[name]; });
      glide.style.left = `${field.offsetLeft + left}px`;
      glide.style.top = `${field.offsetTop}px`;
      glide.style.height = `${field.offsetHeight}px`;
      glide.style.width = `${room}px`;
      glide.hidden = false;
      glide.style.display = "flex";   // measured as shown, whatever the box holds now
      const travel = first.offsetWidth;   // the words and the gap after them: one run
      const wide = travel - (parseFloat(getComputedStyle(first).paddingRight) || 0);   // the words alone
      glide.style.display = "";
      if (wide <= room + 1) { off(); return; }
      if (run.children.length < 2) copy();   // the start again, following on, so the run goes round without a jump
      glide.style.setProperty("--glide-shift", `${-travel}px`);
      glide.style.setProperty("--glide-time", `${(travel / speed() / (1 - REST)).toFixed(2)}s`);
      form.classList.add("has-glide");
    };
    // Fitted when the observer first reports, once the page is laid out anyway and before it is drawn, and again in
    // the frame after the page's own font is ready. Fitted as the script ran, it made the browser lay the whole page
    // out early to measure one box: a third of a second on a phone with a long list.
    const later = () => requestAnimationFrame(fit);
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(later);
    if (window.ResizeObserver) new ResizeObserver(fit).observe(field);
    else { fit(); window.addEventListener("resize", fit); }
  };
  document.querySelectorAll(".hint-glide").forEach(wire);
}

// Rip on a search that found nothing (web/rip_help.py; the owner, 2 Dec 2026: "rip should kick into any search that
// ends with no matches and try and help"). Once the page is shown he reads the words: the raptor's line says he is
// looking, then what he thinks they meant, and the closest products the site has go under the heading, in place of
// Popular right now. Without an answer the card is as it was. Run again on a list swapped in (ripraptor:content).
function ripHelp(root) {
  const help = root.querySelector && root.querySelector("[data-rip-help]:not([data-rip-asked])");
  const line = document.querySelector("[data-rip-line]");
  if (!help || !line || !window.fetch) return;
  help.dataset.ripAsked = "";
  const was = { text: line.textContent, hidden: line.hidden };
  const back = () => { line.textContent = was.text; line.hidden = was.hidden; };
  line.textContent = help.dataset.ripLooking || "";
  line.hidden = false;
  fetch(help.dataset.ripHelp, { headers: { "X-Rip-Help": "1" }, credentials: "same-origin" })
    .then((response) => (response.ok ? response.json() : null))
    .then((found) => {
      if (found && found.say) line.textContent = found.say;
      else back();
      if (found && found.html) {
        help.querySelector("[data-rip-help-picks]").innerHTML = found.html;   // the site's own rendered rows
        settleImages(help);   // a picture that will not load gives way to its outline, as in the rest of the page
        help.hidden = false;
        const popular = document.getElementById("no-luck-popular");
        if (popular) popular.closest("section").hidden = true;
      }
    })
    .catch(back);
}
ripHelp(document);
document.addEventListener("ripraptor:content", (event) => ripHelp(event.detail || document));

// Apply filters as soon as one changes; the "Show results" button is kept for visitors without JavaScript. On
// game, set and search pages browse.js answers the submit by changing the list in place. Run again for a form
// those pages swap in later (ripraptor:content), once per form.
function autosubmit(root) {
  root.querySelectorAll("form[data-autosubmit]:not([data-autosubmit-ready])").forEach((form) => {
    form.dataset.autosubmitReady = "";
    form.querySelectorAll("[data-autosubmit-hide]").forEach((el) => {
      el.hidden = true;
    });
    form.addEventListener("change", () => {
      if (typeof form.requestSubmit === "function") {
        form.requestSubmit();
      } else {
        form.submit();
      }
    });
  });
}
autosubmit(document);

// A plan (web/plan.html): the list changes in place as soon as a choice does, and the button goes to it. The owner,
// 31 Dec 2026: "I clicked build my list and nothing happened": the list was built already, and off the screen.
const planForm = document.querySelector("[data-plan-form]");
if (planForm && window.fetch && window.DOMParser) {
  let shown = new URLSearchParams(new FormData(planForm)).toString();
  let asking = 0;
  const line = document.querySelector("[data-plan-status]");
  const say = (busy) => {
    line.textContent = busy ? line.dataset.busy : "";
  };
  const go = () => {
    const list = document.getElementById("list");
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const heading = list.querySelector("h2");
    heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
    list.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "start" });
  };
  const show = (then) => {
    const asked = new URLSearchParams(new FormData(planForm)).toString();
    const mine = ++asking;
    const answer = document.querySelector("[data-plan-answer]");
    if (asked === shown) {
      say(false);
      answer.removeAttribute("aria-busy");
      if (then) then();
      return;
    }
    const address = `${planForm.action.split("#")[0]}?${asked}`;
    answer.setAttribute("aria-busy", "true");
    say(true);
    fetch(address, { credentials: "same-origin" })
      .then((response) => (response.ok ? response.text() : Promise.reject(new Error(response.status))))
      .then((html) => {
        if (mine !== asking) return;
        const fresh = new DOMParser().parseFromString(html, "text/html").querySelector("[data-plan-answer]");
        if (!fresh) throw new Error("no list");
        const put = document.importNode(fresh, true);
        answer.replaceWith(put);
        say(false);
        shown = asked;
        window.history.replaceState(window.history.state, "", address);
        document.dispatchEvent(new CustomEvent("ripraptor:content", { detail: put }));
        if (then) then();
      })
      .catch(() => {
        if (mine === asking) window.location.assign(address);
      });
  };
  planForm.addEventListener("change", () => show());
  planForm.addEventListener("submit", (event) => {
    event.preventDefault();
    show(go);
  });
}

// A filter pill is as wide as its chosen option, not its widest one: "Type" stays short until a type is picked.
// Without this the browser sizes each select to its longest option and the pills take a row each on a phone.
// Every pill's words measured before any pill is sized: measured and sized in turn, the browser laid the page out
// again for each pill.
const fitPills = () => {
  const pills = [];
  document.querySelectorAll(".pill select").forEach((select) => {
    const option = select.options[select.selectedIndex];
    if (!option) return;
    const probe = document.createElement("span");
    probe.textContent = option.text;
    probe.style.cssText = "position:absolute;visibility:hidden;white-space:nowrap;font:inherit";
    select.parentNode.append(probe);
    pills.push([select, probe]);
  });
  const widths = pills.map(([, probe]) => Math.ceil(probe.getBoundingClientRect().width));
  pills.forEach(([select, probe], i) => {
    select.style.width = `calc(${widths[i]}px + 1.2rem + 4px)`;
    probe.remove();
  });
};
fitPills();
if (document.fonts && document.fonts.ready) document.fonts.ready.then(fitPills);

// Results as you type. The form still submits normally to the full results
// page, so nothing here is required.
document.querySelectorAll("form[data-live-search]").forEach((form) => {
  const input = form.querySelector("input[name=q]");
  const panel = document.querySelector(`[data-live-panel="${input.id}"]`);
  if (!input || !panel) return;
  const status = panel.querySelector(".live__status");
  const list = panel.querySelector(".live__results");
  // The cross at the menu's top right, and Clear searches over the recent ones (the owner, 29 Nov 2026).
  const closer = panel.querySelector("[data-live-close]");
  const clearer = panel.querySelector("[data-live-clear]");
  const endpoint = form.dataset.liveSearch;
  // The form goes through Rip (via=box); the script's own links (all results, recent searches) are plain searches.
  const plainSearch = form.dataset.plainSearch || form.action;
  const wording = { checking: form.dataset.checking, none: form.dataset.none, all: form.dataset.all };
  // On a game's page the box searches that game (its hidden field), so what it offers as you type is that game's too.
  const inGame = form.querySelector('input[name="game"]')?.value || "";
  let timer = null;
  let latest = 0;
  let index = null; // filled only when the endpoint returns everything (static preview)

  const fill = (text, query) => text.replace("{query}", query);

  let selected = -1;
  const items = () => Array.from(list.querySelectorAll(".live__item, .live__all"));
  const select = (index) => {
    const all = items();
    selected = all.length ? Math.max(-1, Math.min(index, all.length - 1)) : -1;
    all.forEach((li, i) => {
      li.setAttribute("aria-selected", i === selected ? "true" : "false");
      li.classList.toggle("live__all--selected", i === selected && li.classList.contains("live__all"));
    });
    input.setAttribute("aria-activedescendant", selected >= 0 ? all[selected].id : "");
  };
  // The box at the foot of a phone (the dock) opens its menu upwards, and the keyboard takes half the screen: the menu
  // is no taller than the room left above the box, so its first lines are never under the status bar (the app's
  // testers, 10 Dec 2026: "The top of the dropdown is hidden behind the status bar"). site.css reads --live-most.
  const view = window.visualViewport;
  const docked = !!form.closest(".feed-dock");
  const fit = () => {
    if (!docked || !view || panel.hidden) return;
    const room = form.getBoundingClientRect().top - view.offsetTop - 16;
    panel.style.setProperty("--live-most", `${Math.max(120, Math.round(room))}px`);
  };
  if (docked && view) { view.addEventListener("resize", fit); view.addEventListener("scroll", fit); }
  // The phone's Back closes the menu before it leaves the page (the app's testers, 10 Dec 2026: with the menu open,
  // Back "exits the app straight to the launcher"). A browser with CloseWatcher (Chrome on Android, so the Play app)
  // hands the open menu Back and Escape. And a page left with its menu open comes back shut and emptied, never
  // showing the old list.
  let watcher = null;
  const watch = () => {
    if (watcher || !("CloseWatcher" in window)) return;
    try {
      watcher = new window.CloseWatcher();
      watcher.onclose = () => { watcher = null; open(false); };
    } catch (e) { watcher = null; }
  };
  const unwatch = () => {
    if (!watcher) return;
    const old = watcher;
    watcher = null;
    old.destroy();
  };
  const open = (isOpen) => {
    panel.hidden = !isOpen;
    input.setAttribute("aria-expanded", isOpen ? "true" : "false");
    if (isOpen) { fit(); watch(); } else { select(-1); unwatch(); }
  };
  const forget = () => {
    open(false);
    list.textContent = "";
    status.textContent = "";
  };
  window.addEventListener("pagehide", forget);
  window.addEventListener("pageshow", (event) => { if (event.persisted) forget(); });

  const show = (query, results) => {
    list.textContent = "";
    select(-1);
    if (clearer) clearer.hidden = true;
    if (!results.length) {
      status.textContent = fill(wording.none, query);
      open(true);
      return;
    }
    status.textContent = "";
    results.forEach((r, i) => {
      const li = document.createElement("li");
      li.className = "live__item";
      li.id = `${input.id}-option-${i}`;
      li.setAttribute("role", "option");
      li.style.setProperty("--i", i);
      const a = document.createElement("a");
      a.href = new URL(r.url, new URL(endpoint, location.href)).href;
      a.className = "live__link";
      const body = document.createElement("span");
      body.className = "live__body";
      const name = document.createElement("span");
      name.className = "live__name";
      name.textContent = r.name;
      const meta = document.createElement("span");
      meta.className = "live__meta";
      meta.textContent = r.meta;
      body.append(name, meta);
      const offer = document.createElement("span");
      offer.className = "live__offer";
      if (r.price) {
        const price = document.createElement("span");
        price.className = "price live__price";
        price.textContent = r.price;
        offer.append(price);
      }
      const stock = document.createElement("span");
      stock.className = `stock stock--${r.state}`;
      stock.textContent = r.stock;
      offer.append(stock);
      a.append(body, offer);
      li.append(a);
      list.append(li);
    });
    const more = document.createElement("li");
    more.className = "live__all";
    more.id = `${input.id}-option-all`;
    more.setAttribute("role", "option");
    const link = document.createElement("a");
    link.href = `${plainSearch}?q=${encodeURIComponent(query)}`;
    link.textContent = fill(wording.all, query);
    more.append(link);
    list.append(more);
    open(true);
  };

  const filterLocally = (query) => {
    const terms = query.toLowerCase().split(/\s+/).filter(Boolean);
    return index.filter((r) => terms.every((t) => r.text.includes(" " + t))).slice(0, 6);
  };

  // Before anything is typed: the searches this browser made before, newest first.
  const recentSearches = () => { try { return JSON.parse(localStorage.getItem("ripraptor.searches")) || []; } catch (e) { return []; } };
  const showRecent = () => {
    const recent = recentSearches();
    list.textContent = "";
    select(-1);
    if (clearer) clearer.hidden = true;
    if (!recent.length || !form.dataset.recent) { open(false); status.textContent = ""; return; }
    status.textContent = form.dataset.recent;
    if (clearer) clearer.hidden = false;
    recent.forEach((term, i) => {
      const li = document.createElement("li");
      li.className = "live__item live__item--recent";
      li.id = `${input.id}-option-${i}`;
      li.setAttribute("role", "option");
      li.style.setProperty("--i", i);
      const a = document.createElement("a");
      a.href = `${plainSearch}?q=${encodeURIComponent(term)}`;
      a.className = "live__link";
      a.textContent = term;
      li.append(a);
      list.append(li);
    });
    open(true);
  };

  // A request for words since typed over is dropped, and what the menu still shows is held to the words now in the
  // box while the newer one is fetched (a test of the site, 15 Dec 2026: the menu "showed Prismatic E while full
  // query typed"). A line that no longer fits the words goes; the last line follows the words.
  let pending = null;
  const drop = () => {
    if (pending) pending.abort();
    pending = null;
  };
  const narrow = (query) => {
    const terms = query.toLowerCase().split(/\s+/).filter(Boolean);
    list.querySelectorAll(".live__item:not(.live__item--recent)").forEach((li) => {
      const name = (li.querySelector(".live__name") || li).textContent.toLowerCase();
      if (!terms.every((t) => name.includes(t))) li.remove();
    });
    list.querySelectorAll(".live__item--recent").forEach((li) => li.remove());
    const all = list.querySelector(".live__all a");
    if (all) {
      all.href = `${plainSearch}?q=${encodeURIComponent(query)}`;
      all.textContent = fill(wording.all, query);
    }
    select(-1);
  };

  const run = async (query) => {
    const id = ++latest;
    drop();
    if (!query) {
      showRecent();
      return;
    }
    if (index) {
      show(query, filterLocally(query));
      return;
    }
    narrow(query);
    status.textContent = wording.checking;
    open(true);
    try {
      const sep = endpoint.includes("?") ? "&" : "?";
      pending = "AbortController" in window ? new AbortController() : null;
      const response = await fetch(`${endpoint}${sep}q=${encodeURIComponent(query)}${inGame ? `&game=${encodeURIComponent(inGame)}` : ""}`,
        { headers: { Accept: "application/json" }, signal: pending ? pending.signal : undefined });
      const data = await response.json();
      if (id !== latest) return;
      pending = null;
      if (data.all) {
        index = data.results;
        show(query, filterLocally(query));
        return;
      }
      show(query, data.results);
    } catch (err) {
      if (id === latest) open(false);
    }
  };

  // Escape closes the menu and keeps what was typed; pressed again, with the menu shut, it clears the box as a search
  // box does, and the emptied box does not open the recent searches (a test of the site, 15 Dec 2026: "Escape in
  // search clears query and opens recent instead of closing suggestions").
  let quiet = false;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    if (quiet) { quiet = false; return; }
    timer = setTimeout(() => run(input.value.trim()), 180);
  });
  input.addEventListener("keyup", (event) => { if (event.key === "Escape") quiet = false; });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      clearTimeout(timer);
      latest += 1;
      drop();
      if (panel.hidden) { quiet = true; return; }
      event.preventDefault();
      open(false);
      return;
    }
    if (panel.hidden) return;
    if (event.key === "ArrowDown") { event.preventDefault(); select(selected + 1); }
    else if (event.key === "ArrowUp") { event.preventDefault(); select(selected - 1); }
    else if (event.key === "Enter" && selected >= 0) {
      event.preventDefault();
      const link = items()[selected].querySelector("a");
      if (link) location.href = link.href;
    }
  });
  document.addEventListener("click", (event) => {
    if (!form.contains(event.target) && !panel.contains(event.target)) open(false);
  });
  if (closer) closer.addEventListener("click", () => open(false));
  if (clearer) {
    clearer.addEventListener("click", () => {
      try { localStorage.removeItem("ripraptor.searches"); } catch (e) { /* private mode */ }
      document.dispatchEvent(new CustomEvent("ripraptor:searches-cleared"));
    });
  }
  // Every search box on the page forgets them at once (the header's and the phone's foot bar).
  document.addEventListener("ripraptor:searches-cleared", () => {
    if (input.value.trim()) return;
    list.textContent = "";
    status.textContent = "";
    if (clearer) clearer.hidden = true;
    open(false);
  });
  input.addEventListener("focus", () => {
    if (list.children.length) open(true);
    else if (!input.value.trim()) showRecent();
  });
});

// When prices were last checked (the line under the header, compact_status.html), counted on from the time itself:
// a page kept a few minutes by the page cache said "Checked 7 minutes ago", then "6 minutes ago" a screen later (the
// app's testers, 10 Dec 2026: "the header counter also went backwards between pages"). The words are the server's
// (web.templatetags.ripraptor ago). The latest check any page of this visit has named is kept, so an older page never
// names an earlier one; past a fortnight the server's own words stay.
const agoWords = (then, now) => {
  const seconds = (now - then) / 1000;
  if (!(seconds >= 0)) return "";
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? "" : "s"} ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  const days = Math.floor(hours / 24);
  if (days === 1) return "yesterday";
  return days < 14 ? `${days} days ago` : "";
};
const tellChecked = () => {
  document.querySelectorAll("[data-checked]").forEach((line) => {
    let then = Date.parse(line.dataset.checked);
    if (!then) return;
    try {
      const seen = Number(sessionStorage.getItem("ripraptor.checked")) || 0;
      if (seen > then && seen <= Date.now()) then = seen;
      else sessionStorage.setItem("ripraptor.checked", String(then));
    } catch (e) { /* private mode: this page's own time */ }
    const words = agoWords(then, Date.now());
    if (words) line.textContent = line.dataset.checkedWords.replace("{ago}", words);
  });
};
tellChecked();
setInterval(tellChecked, 30000);
window.addEventListener("pageshow", tellChecked);

// A search bar's submit: Rip may read the words first (web.views.voice_search, via=box), which takes a moment, so the
// box says at once that it is searching, with the spinner a spoken search shows, until the next page. The words stay
// in the box and are sent as typed.
document.querySelectorAll("form[data-plain-search]").forEach((form) => {
  const input = form.querySelector("input[name=q]");
  if (!input) return;
  form.addEventListener("submit", () => {
    const words = input.value.trim();
    if (!words) return;
    form.classList.add("is-searching");
    form.setAttribute("aria-busy", "true");
    // Locked until the next page, as a spoken search is: read-only (still sent, and no clear button) and no microphone.
    input.readOnly = true;
    form.querySelectorAll("[data-voice]").forEach((button) => { button.disabled = true; });
    const status = form.querySelector("[data-voice-status]");
    if (status) {
      status.textContent = (form.dataset.searching || "").replace("{words}", words);
      status.hidden = false;
    }
  });
});
window.addEventListener("pageshow", () => {
  document.querySelectorAll("form[data-plain-search].is-searching").forEach((form) => {
    form.classList.remove("is-searching");
    form.removeAttribute("aria-busy");
    const input = form.querySelector("input[name=q]");
    if (input) input.readOnly = false;
    form.querySelectorAll("[data-voice]").forEach((button) => { button.disabled = false; });
  });
});

// The search box's card while a search is found (feed_dock.html; the owner's design, 20 Dec 2026): its bar creeps on
// towards its end, a step every 400 ms and each smaller than the last, until the next page comes, so a search that takes
// a few seconds is seen to be moving. Whatever sent the search (typed, above; spoken or a photo, ask-input.js) marks the
// box is-searching: the bar follows the mark, and starts from nothing again once it goes. With reduced motion it waits
// part way, still.
document.querySelectorAll("[data-search-progress]").forEach((bar) => {
  const form = bar.closest("form");
  if (!form || !window.MutationObserver) return;
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  let timer = 0;
  let done = 0;
  const show = () => bar.style.setProperty("--search-done", String(done));
  const follow = () => {
    const searching = form.classList.contains("is-searching");
    if (searching && !done) {
      done = 0.15;
      show();
      if (!still.matches) timer = setInterval(() => { done += (0.92 - done) * 0.1; show(); }, 400);
    } else if (!searching && done) {
      clearInterval(timer);
      timer = 0;
      done = 0;
      show();
    }
  };
  new MutationObserver(follow).observe(form, { attributes: true, attributeFilter: ["class"] });
  follow();
});

// A press on a buy button: its raptor snaps once (.is-chomping in site.css) as the shop opens in a new tab, so the tap
// is felt. Only a class changes; a press during the snap leaves it to finish.
document.addEventListener("click", (event) => {
  const button = event.target.closest && event.target.closest(".buy-now, .button--buy, .buy-bar__buy");
  if (button) button.classList.add("is-chomping");
});
document.addEventListener("animationend", (event) => {
  if (event.animationName === "chomp") event.target.closest(".is-chomping")?.classList.remove("is-chomping");
});

// One-time reveals for lists below the fold. Nothing replays on scroll.
if ("IntersectionObserver" in window && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
  // Not a list's cards: a list is there as soon as the page is, so a filter change or a scroll never waits on it.
  const targets = document.querySelectorAll(".saving, .drop, .trending__item");
  const observer = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add("is-visible");
        observer.unobserve(entry.target);
      }
    });
  }, { rootMargin: "0px 0px -8% 0px" });
  // Every position read before any is marked: marked as each was read, the browser worked the page's styles out
  // again for every one. One on screen already has no delay for the first view.
  const below = Array.from(targets).filter((el) => el.getBoundingClientRect().top >= window.innerHeight);
  below.forEach((el) => {
    el.classList.add("reveal");
    observer.observe(el);
  });
}

// Product images settle in once loaded rather than popping, in the page and in lists added later
// (the stock tabs send ripraptor:content with the new list).
// A resized copy the shop's CDN cannot make (the shop replaced the file) falls back to the address we hold.
// A picture that will not load at all (the shop deleted or renamed it) gives way to its product type's outline,
// from the page's one set of them (picture_outlines.html), as a product with no picture shows: never a broken
// picture with the product's name spilling out. The owner, 11 Nov 2026, with two sets on the home page.
// The page's one set of outlines, looked up once: a list of two thousand pictures asked for it once a picture, each time
// through the whole page.
let outlineKit = null;
function outline(img) {
  const kit = outlineKit || (outlineKit = document.querySelector("template[data-outlines]"));
  const kind = img.dataset.type || "";
  const holder = kit && (kit.content.querySelector(`[data-outline="${kind.replace(/[^a-z_]/g, "")}"]`)
    || kit.content.querySelector("[data-outline]"));
  const shape = holder && holder.firstElementChild;
  if (shape) img.replaceWith(shape.cloneNode(true));
  else img.hidden = true;
}
function fullSize(img) {
  const full = img.dataset.full;
  if (!full || img.getAttribute("src") === full) {
    outline(img);
    return;
  }
  img.removeAttribute("srcset");
  img.removeAttribute("sizes");
  img.src = full;
}
// Each picture once: a list that grows in place (a game's Show all, feed.js) sends ripraptor:content with the whole list,
// and a picture given two error listeners would skip its full-size copy for its outline.
const settledImages = new WeakSet();
function settleImages(root) {
  root.querySelectorAll(".product-image img").forEach((img) => {
    if (settledImages.has(img)) return;
    settledImages.add(img);
    if (img.complete && img.naturalWidth === 0) fullSize(img);
    else if (img.complete) img.classList.add("is-loaded");
    else img.addEventListener("load", () => img.classList.add("is-loaded"), { once: true });
    img.addEventListener("error", () => fullSize(img));
  });
}
settleImages(document);
document.addEventListener("ripraptor:content", (event) => {
  settleImages(event.detail);
  autosubmit(event.detail);
  fitPills();
});

// The refresh dots under the logo (web/refresh.py): the page says when the next stock recheck is; this counts the
// seconds down while the page stays open (and on a page served from the cache), and closes the tapped line five
// seconds after it opens, fading it first.
{
  const pulse = document.querySelector("[data-refresh]");
  let next = pulse && Date.parse(pulse.dataset.next);
  const cycle = pulse && Number(pulse.dataset.cycle) * 1000;
  if (pulse && next && cycle) {
    const dots = pulse.querySelectorAll(".pulse__dot");
    const note = pulse.querySelector(".pulse__note");
    const when = (left) => {
      const seconds = Math.ceil(left / 1000);
      if (seconds < 60) return pulse.dataset.seconds.replace("{s}", seconds);
      return pulse.dataset.time.replace("{m}", Math.floor(seconds / 60)).replace("{s}", seconds % 60);
    };
    // A list is looked at again every cycle, and a kept page may be older than one: count to the next, half a minute
    // after saying the last is under way.
    const repeats = "repeats" in pulse.dataset;
    const tick = () => {
      while (repeats && Date.now() - next > 30000) next += cycle;
      const left = next - Date.now();
      const lit = left <= 0 ? dots.length : Math.min(dots.length - 1, Math.max(0, Math.round(dots.length * (1 - left / cycle))));
      dots.forEach((dot, i) => dot.classList.toggle("is-on", i < lit));
      if (note) note.textContent = left <= 0 ? pulse.dataset.now : pulse.dataset.note.replace("{time}", when(left));
    };
    tick();
    setInterval(tick, 1000);
    let closing = [];
    pulse.addEventListener("toggle", () => {
      closing.forEach(clearTimeout);
      closing = [];
      pulse.classList.remove("is-fading");
      if (!pulse.open) return;
      closing.push(setTimeout(() => {
        pulse.classList.add("is-fading");
        closing.push(setTimeout(() => { pulse.open = false; pulse.classList.remove("is-fading"); }, 400));
      }, 5000));
    });
  }
}

// The header's Games menu on a desktop screen (header.html, data-nav-menu): a plain details element that opens without
// script. This closes it on a tap or click anywhere else, on Escape (focus back on its button), and when another
// menu opens.
{
  const menus = document.querySelectorAll("[data-nav-menu]");
  if (menus.length) {
    document.addEventListener("click", (event) => {
      menus.forEach((menu) => { if (menu.open && !menu.contains(event.target)) menu.open = false; });
    });
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      menus.forEach((menu) => {
        if (!menu.open) return;
        menu.open = false;
        menu.querySelector("summary").focus();
      });
    });
  }
}

// The sets on the home page on a desktop screen (compact/home.html, data-desk-tabs): a tab for each game. Without
// script each tab is a link to the game's page; with it, a tab shows that game's sets in place, so the page stays put.
// Arrow keys move along the tabs, as in any row of tabs.
{
  const box = document.querySelector("[data-desk-tabs]");
  const row = box && box.querySelector(".dt-tabs");
  if (row) {
    const tabs = Array.from(row.querySelectorAll("[data-tab]"));
    const panelFor = (tab) => box.querySelector(`[data-panel="${tab.dataset.tab}"]`);
    const pick = (chosen, focus) => {
      tabs.forEach((tab) => {
        const on = tab === chosen;
        tab.setAttribute("aria-selected", on ? "true" : "false");
        tab.tabIndex = on ? 0 : -1;
        panelFor(tab).hidden = !on;
      });
      if (focus) chosen.focus();
    };
    row.setAttribute("role", "tablist");
    tabs.forEach((tab) => {
      const panel = panelFor(tab);
      tab.id = `dt-tab-${tab.dataset.tab}`;
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-controls", panel.id = `dt-panel-${tab.dataset.tab}`);
      tab.removeAttribute("aria-current");
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", tab.id);
      tab.addEventListener("click", (event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;   // a new tab still opens the page
        event.preventDefault();
        pick(tab, false);
      });
      tab.addEventListener("keydown", (event) => {
        const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
        if (!step) return;
        event.preventDefault();
        pick(tabs[(tabs.indexOf(tab) + step + tabs.length) % tabs.length], true);
      });
    });
    pick(tabs[0], false);
  }
}

// Rip's Picks and the plans (includes/rips_picks.html, plan_row.html): two arrows each, shown while the row holds more than the screen, each
// moving it on by the cards in sight. The browser's scrolling does the moving and a swipe needs none of this. An arrow
// with nothing left its way is dimmed, not removed, so a press on it never lands on something else.
document.querySelectorAll("[data-picks-row]").forEach((box) => {
  const row = box.querySelector("[data-picks-track]");
  const arrows = box.querySelector("[data-picks-arrows]");
  if (!row || !arrows) return;
  const buttons = Array.from(arrows.querySelectorAll("[data-step]"));
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const update = () => {
    const most = row.scrollWidth - row.clientWidth;
    arrows.hidden = most <= 4;
    buttons.forEach((button) => {
      const ended = button.dataset.step === "1" ? row.scrollLeft >= most - 4 : row.scrollLeft <= 4;
      button.setAttribute("aria-disabled", ended ? "true" : "false");
    });
  };
  buttons.forEach((button) => button.addEventListener("click", () => {
    row.scrollBy({ left: Number(button.dataset.step) * row.clientWidth, behavior: still.matches ? "instant" : "smooth" });
  }));
  let waiting = 0;
  row.addEventListener("scroll", () => {
    if (!waiting) waiting = requestAnimationFrame(() => { waiting = 0; update(); });
  }, { passive: true });
  // Read when the observer first reports, once the page is laid out anyway, and again when the width changes.
  if (window.ResizeObserver) new ResizeObserver(update).observe(row);
  else update();
});

// Christmas gifts (season/christmas_gifts.html, data-gifts; the owner's brief, 3 Dec 2026): three panels of tiles side
// by side, moved between by the browser's own scrolling, which snaps to one at a time and stops at the first and the
// last. Without this file a swipe still works and each tab is a link to its panel. With it the row is a set of tabs:
// the one in view is marked, a tap brings its panel in (at once for those who ask for less motion), the arrow keys,
// Home and End move along the row, and the panels out of view are inert, so their tiles are out of the tab order.
// Nothing moves until the shopper swipes, taps or keys. The panel in view is read from where the scrolling is as it
// moves, so the tab changes as a swipe passes half way, and a page come back to, which the browser opens scrolled as
// it was left, has the right tab marked. Only the browser's scrolling moves; nothing here runs on a pointer's move.
// Run again for a game's page whose list was swapped back in (ripraptor:content).
function giftTabs(root) {
  const box = root.querySelector("[data-gifts]:not([data-gifts-on])");
  const row = box && box.querySelector("[data-gifts-tabs]");
  const track = box && box.querySelector("[data-gifts-panels]");
  if (!row || !track) return;
  const tabs = Array.from(row.querySelectorAll(".gifts__tab"));
  const panels = tabs.map((tab) => track.querySelector(`[id="${tab.hash.slice(1)}"]`));
  if (!tabs.length || panels.some((panel) => !panel)) return;
  box.dataset.giftsOn = "";
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const inView = () => Math.max(0, Math.min(tabs.length - 1, Math.round(track.scrollLeft / (track.clientWidth || 1))));
  let current = -1;
  let going = null;   // the panel a tap or key is bringing in: the tab is not changed by the panels passed on the way

  const mark = (index) => {
    if (index === current) return;
    current = index;
    tabs.forEach((tab, i) => {
      tab.setAttribute("aria-selected", i === index ? "true" : "false");
      tab.tabIndex = i === index ? 0 : -1;
      panels[i].inert = i !== index;
    });
  };
  const show = (index, focus) => {
    index = Math.max(0, Math.min(tabs.length - 1, index));
    going = index;
    mark(index);
    track.scrollTo({ left: index * track.clientWidth, behavior: still.matches ? "instant" : "smooth" });
    if (inView() === index) going = null;
    if (focus) tabs[index].focus({ preventScroll: true });
  };

  row.setAttribute("role", "tablist");
  tabs.forEach((tab, index) => {
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-controls", panels[index].id);
    panels[index].setAttribute("role", "tabpanel");
    panels[index].setAttribute("aria-labelledby", tab.id);
    tab.addEventListener("click", (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      show(index, false);
    });
    tab.addEventListener("keydown", (event) => {
      const to = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: tabs.length - 1, " ": index }[event.key];
      if (to === undefined || event.metaKey || event.ctrlKey || event.altKey) return;
      event.preventDefault();
      show(to, true);
    });
  });
  // A swipe, or the browser putting the row back where it was left: the tab follows the panel in view.
  track.addEventListener("scroll", () => {
    const index = inView();
    if (going !== null) {
      if (index === going) going = null;
      return;
    }
    mark(index);
  }, { passive: true });
  // A finger or a wheel takes over from a tap's own move.
  ["touchstart", "pointerdown", "wheel"].forEach((type) => track.addEventListener(type, () => { going = null; }, { passive: true }));
  track.addEventListener("scrollend", () => { going = null; mark(inView()); });
  // A screen turned or a window resized: the panel in view stays the one in view. Not for a change of height alone
  // (a phone's address bar sliding away), which moves nothing sideways.
  let width = 0;
  window.addEventListener("resize", () => {
    if (!box.isConnected || current < 0 || track.clientWidth === width) return;
    width = track.clientWidth;
    track.scrollTo({ left: current * width, behavior: "instant" });
  });
  // Where the row is, read when the observer first reports: once the page is laid out anyway and before it is drawn.
  // Read as the script ran, it made the browser lay the whole page out early: half a second on a phone with a long
  // list under it.
  const start = () => { width = track.clientWidth; mark(inView()); };
  if (window.ResizeObserver) {
    const first = new ResizeObserver(() => { first.disconnect(); start(); });
    first.observe(track);
  } else start();
}
giftTabs(document);
document.addEventListener("ripraptor:content", (event) => giftTabs(event.detail && event.detail.querySelector ? event.detail : document));

// A shop's discount code (discount_code.html): Copy is shown only where this browser can copy, and says Copied for a
// moment once it has. Without it the code is there to read and type.
(() => {
  if (!navigator.clipboard || !window.isSecureContext) return;
  const show = () => document.querySelectorAll("[data-copy-code][hidden]").forEach((button) => { button.hidden = false; });
  show();
  document.addEventListener("ripraptor:content", show);
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-copy-code]");
    if (!button) return;
    navigator.clipboard.writeText(button.dataset.copyCode).then(() => {
      if (!button.dataset.label) button.dataset.label = button.innerHTML;
      button.textContent = button.dataset.copied || "";
      setTimeout(() => { button.innerHTML = button.dataset.label; }, 2000);
    }).catch(() => {});
  });
})();

// The watchlist's count in the header (web/shopping.py): a cookie that holds only the number, so the header,
// cached for everyone, shows each visitor their own.
(() => {
  const found = document.cookie.match(/(?:^|; )rr_list_n=(\d+)/);
  const count = found ? parseInt(found[1], 10) : 0;
  document.querySelectorAll("[data-list-count]").forEach((el) => { el.textContent = count > 0 ? `(${count})` : ""; });
})();

// Interest, for the cards that ask something of the visitor (install.js, refer-card.js): a review, 1 Dec 2026, asked
// to "delay PWA and referral banners until after a high-intent action", and the owner agreed. This browser notes the
// day of the first such action, saving a product (a Save button, a swipe right or Save these on a shared watchlist),
// asking for an alert or going to a shop, and the cards wait until it has. It never leaves the browser.
{
  const KEEN = "ripraptor.keen";
  const keen = () => {
    try { if (!localStorage.getItem(KEEN)) localStorage.setItem(KEEN, new Date().toISOString().slice(0, 10)); } catch (e) { /* storage blocked: the cards never ask */ }
  };
  // The day of the first shop link alone, by the device's own date, for the Trustpilot review card (review-card.js),
  // which asks only someone who went to a shop and came back another day.
  const SHOP = "ripraptor.shop";
  const shop = () => {
    const d = new Date();
    const day = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    try { if (!localStorage.getItem(SHOP)) localStorage.setItem(SHOP, day); } catch (e) { /* storage blocked: the card never asks */ }
  };
  document.addEventListener("click", (event) => {
    if (event.target.closest('a[href^="/go/"]')) shop();
    if (event.target.closest('a[href^="/go/"], [data-watch], [data-deck-save]')) keen();
  });
  document.addEventListener("submit", (event) => {
    if (event.target.closest("[data-list-form], .alert-box__form")) keen();
  });
  window.ripKeen = keen;
}

// Light or dark (tokens.css, Dark mode). The page follows the device by itself; this shows the choice in the footer
// and keeps it in this browser (ripraptor.theme), where the small script in the head reads it before the first
// paint. A phone's header has one button that turns the page to the other look (header.html): site.css shows the
// right one, so it only has to choose. A browser too old for the dark colours never sees either.
{
  if (window.CSS && CSS.supports && CSS.supports("color", "light-dark(#000, #fff)")) {
    const KEY = "ripraptor.theme";
    const root = document.documentElement;
    const bars = { light: "#ffffff", dark: "#141519" };
    const box = document.querySelector("[data-theme-choice]");
    const show = () => {
      if (!box) return;
      const chosen = root.dataset.theme || "";
      box.querySelectorAll("[data-theme-set]").forEach((button) => {
        button.setAttribute("aria-pressed", String(button.dataset.themeSet === chosen));
      });
    };
    const choose = (choice) => {
      if (choice) root.dataset.theme = choice; else delete root.dataset.theme;
      try { if (choice) localStorage.setItem(KEY, choice); else localStorage.removeItem(KEY); } catch (e) { /* private mode */ }
      // The browser's own bars and form controls follow the choice too.
      const scheme = document.querySelector('meta[name="color-scheme"]');
      if (scheme) scheme.setAttribute("content", choice || "light dark");
      // (A seasonal theme that colours the header has one tag with no media, which stays as it is.)
      document.querySelectorAll('meta[name="theme-color"][media]').forEach((meta) => {
        const system = (meta.getAttribute("media") || "").includes("dark") ? "dark" : "light";
        meta.setAttribute("content", bars[choice || system]);
      });
      show();
    };
    if (box) {
      box.hidden = false;
      show();
      box.addEventListener("click", (event) => {
        const button = event.target.closest("[data-theme-set]");
        if (button) choose(button.dataset.themeSet);
      });
    }
    // The header's button: the look it names, kept like a choice in the footer. The button tapped is then hidden and
    // the other shown in its place, so a keyboard keeps its place on that one.
    document.addEventListener("click", (event) => {
      const button = event.target.closest("[data-theme-flip]");
      if (!button) return;
      const choice = button.dataset.themeFlip;
      choose(choice);
      const other = document.querySelector(`[data-theme-flip="${choice === "dark" ? "light" : "dark"}"]`);
      if (other && document.activeElement === button) other.focus({ preventScroll: true });
    });
  }
}

// The app's opening (site.css, The app's opening; the head script marks <html>). The page is covered by the launch
// screen's colour until it is ready to be seen whole: loaded, with its fonts and the pictures on screen, then a pause
// for the phone to take its own launch screen away. Then the tear runs and the halves part (is-launch-go). The
// browser's bar gets its own colour back as they part, and the pieces are taken away once they have gone.
{
  const root = document.documentElement;
  if (root.classList.contains("is-launching")) {
    const SETTLE = 350;   // the phone's launch screen fades once the page has loaded
    const MOST = 2500;    // the page is never covered longer than this waiting, loaded or not
    let going = false;
    const go = () => { if (!going) { going = true; root.classList.add("is-launch-go"); } };
    const restore = () => document.querySelectorAll("meta[data-launch-was]").forEach((meta) => {
      meta.setAttribute("content", meta.dataset.launchWas);
      meta.removeAttribute("data-launch-was");
    });
    const done = () => { restore(); root.classList.remove("is-launching", "is-launch-go"); };
    const loaded = new Promise((resolve) => {
      if (document.readyState === "complete") resolve(); else addEventListener("load", resolve, { once: true });
    });
    const onScreen = () => Array.from(document.images)
      .filter((img) => { const box = img.getBoundingClientRect(); return box.width > 0 && box.bottom > 0 && box.top < innerHeight; })
      .map((img) => (img.decode ? img.decode().catch(() => {}) : null));
    loaded
      .then(() => Promise.all([document.fonts ? document.fonts.ready : null, ...onScreen()]))
      .then(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))))
      .then(() => setTimeout(go, SETTLE));
    setTimeout(go, MOST);
    root.addEventListener("animationstart", (event) => { if (/^launch-up/.test(event.animationName)) restore(); });
    root.addEventListener("animationend", (event) => { if (/^launch-down/.test(event.animationName)) done(); });
    setTimeout(done, MOST + 2000);
  }
}

// Grid or list on a desktop screen (compact_switch.html): the products as cards or as the phone's rows. The choice is
// kept in this browser (ripraptor.view) and put on <html> before the first paint (theme_head.html), so a list never
// flashes the other way. The buttons are drawn from the first paint where script runs (site.css, html.has-js), so the
// switches beside them never move aside once the page is drawn; without script they are not drawn and a desktop screen
// shows the grid.
(() => {
  const root = document.documentElement;
  document.querySelectorAll("[data-view-switch]").forEach((box) => {
    const buttons = box.querySelectorAll("[data-view]");
    const show = (view) => {
      root.classList.toggle("view-list", view === "list");
      buttons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.view === view)));
    };
    show(root.classList.contains("view-list") ? "list" : "grid");
    buttons.forEach((button) => button.addEventListener("click", () => {
      show(button.dataset.view);
      try { localStorage.setItem("ripraptor.view", button.dataset.view); } catch (e) { /* kept for this page only */ }
    }));
    box.hidden = false;
  });
})();

// Questions that fold (hub-faq, data-fold; the owner's brief of 26 Nov 2026: "expandable FAQ sections"). The page is
// sent with every answer open, so a search engine and a page without this file read them all; this folds them to their
// questions, each opened with a tap. Until 22 Dec 2026 only on a desktop screen; the owner then asked for the searches
// people make to be answered "without ... banging text everywhere", so a phone folds them too.
(() => {
  document.querySelectorAll("details[data-fold]").forEach((item) => { item.open = false; });
})();

// The footer's groups of links: rows a tap opens on a phone, open columns from a tablet up (site.css lays them out).
// There each is a heading, not a button, so it leaves the tab order; and a browser too old for ::details-content has
// them opened here.
{
  const wide = window.matchMedia("(min-width: 48rem)");
  const groups = document.querySelectorAll(".site-footer__group");
  const lay = () => groups.forEach((group) => {
    group.open = wide.matches;
    group.querySelector("summary").tabIndex = wide.matches ? -1 : 0;
  });
  if (wide.matches) lay();
  wide.addEventListener("change", lay);
}
