// Watchlist (web/shopping.py). The list is a cookie the server reads, so the
// watchlist page, its plan and every Save link work without this file: Save
// opens the watchlist with the product ready to save. This file saves in
// place instead. It also keeps a copy of the saved products in this browser
// (localStorage), so a Save button on a page served from the shared cache
// shows whether it is saved, and the swipe page, Recently viewed and the
// home page's interests can read them.
(() => {
  const STORE = "ripraptor.saved";          // the copy; deck.js, history.js and interest.js read it too
  const MOVED = "ripraptor.saved.moved";    // a list kept only in this browser (before 9 Dec 2026) went onto the watchlist
  const load = (key, fallback) => { try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch (e) { return fallback; } };
  const store = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* private mode */ } };
  const slugOf = (item) => (item && (item.slug || (item.url || "").split("/").filter(Boolean).pop())) || "";
  const pounds = (value) => { const n = parseFloat(String(value || "").replace(/[^0-9.]/g, "")); return n > 0 ? n.toFixed(2) : ""; };
  const mirror = () => { const list = load(STORE, []); return Array.isArray(list) ? list.filter(slugOf) : []; };
  const slugs = () => mirror().map(slugOf);
  const counted = () => { const found = document.cookie.match(/(?:^|; )rr_list_n=(\d+)/); return found ? Number(found[1]) : 0; };
  const page = document.querySelector("[data-watchlist]");

  function paintCount(count) {
    document.querySelectorAll("[data-list-count]").forEach((el) => { el.textContent = count > 0 ? `(${count})` : ""; });
  }

  function paintLinks() {
    const on = new Set(slugs());
    document.querySelectorAll("[data-watch]").forEach((a) => {
      const active = on.has(a.dataset.watch);
      a.classList.toggle("is-saved", active);
      a.setAttribute("role", "button");
      a.setAttribute("aria-pressed", active ? "true" : "false");
      const label = a.querySelector("[data-watch-label]");
      if (label) label.textContent = active ? a.dataset.savedLabel : a.dataset.saveLabel;
    });
  }

  // One change at a time, each after the last one's cookie is set, so two quick presses both count.
  let queue = Promise.resolve();
  let waiting = 0;
  function send(url, body) {
    waiting += 1;
    const sent = queue.then(() => fetch(url, { method: "POST", body, credentials: "same-origin", headers: { Accept: "application/json" } }))
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((answer) => { waiting -= 1; follow(answer); return answer; }, (error) => { waiting -= 1; throw error; });
    queue = sent.catch(() => {});
    return sent;
  }

  // The server's list is the one that counts: once nothing else is on its way, the copy keeps only what is on it.
  function follow(answer) {
    paintCount(answer.count);
    if (waiting) return;
    const on = new Set(answer.slugs || []);
    store(STORE, mirror().filter((item) => on.has(slugOf(item))));
    paintLinks();
  }

  const form = (values) => { const body = new FormData(); Object.entries(values).forEach(([k, v]) => body.append(k, v)); return body; };

  // Save from a page: the product (as the swipe page or a Save button describes it) goes on the copy at once and on
  // the watchlist on the server, which works out the price it was saved at itself.
  function save(item) {
    const slug = slugOf(item);
    if (!slug) return Promise.reject(new Error("no product"));
    const list = mirror();
    if (!list.some((s) => slugOf(s) === slug)) {
      list.push({ ...item, slug, savedAt: new Date().toISOString().slice(0, 10) });
      store(STORE, list);
    }
    paintLinks();
    return send(`/watchlist/save/${encodeURIComponent(slug)}/`, form({})).then((answer) => {
      if (!(answer.slugs || []).includes(slug)) {
        store(STORE, mirror().filter((s) => slugOf(s) !== slug));
        paintLinks();
        throw new Error("full");
      }
      return answer;
    });
  }

  function unsave(slug) {
    store(STORE, mirror().filter((s) => slugOf(s) !== slug));
    paintLinks();
    return send(`/watchlist/unsave/${encodeURIComponent(slug)}/`, form({}));
  }

  function clear() {
    store(STORE, []);
    paintLinks();
    return send("/shopping-list/clear/", form({}));
  }

  window.ripWatch = { save, unsave, clear, saved: mirror };

  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-watch]");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    const slug = a.dataset.watch;
    const done = slugs().includes(slug) ? unsave(slug) : save({
      id: Number(a.dataset.watchId) || 0, slug, name: a.dataset.watchName, url: a.dataset.watchUrl,
      price: a.dataset.watchPrice ? `£${a.dataset.watchPrice}` : "",
    });
    // Full, or the server could not be reached: the watchlist page says why, as it does without script.
    done.catch(() => { location.href = a.href; });
  });

  // A list added later (the stock tabs) shows which of its products are saved.
  document.addEventListener("ripraptor:content", () => paintLinks());

  // The copy follows the watchlist page, which has the list as the server holds it.
  function fromPage() {
    const on = (page.dataset.listSlugs || "").split(",").filter(Boolean);
    const known = new Map(mirror().map((item) => [slugOf(item), item]));
    const rows = new Map([...page.querySelectorAll("[data-watch-row]")].map((row) => [row.dataset.watchRow, row]));
    store(STORE, on.map((slug) => known.get(slug) || {
      id: Number(rows.get(slug)?.dataset.watchId) || 0, slug, name: rows.get(slug)?.dataset.watchName || "",
      url: rows.get(slug)?.dataset.watchUrl || "", price: "", savedAt: "",
    }));
  }

  const kept = mirror();
  if (!load(MOVED, false) && kept.length) {
    // A watchlist kept only in this browser: put it on the server's list once, with the prices it was saved at.
    const items = kept.map((item) => { const at = pounds(item.price); return at ? `${slugOf(item)}@${at}` : slugOf(item); });
    send("/watchlist/save-all/", form({ items: items.join(",") })).then((answer) => {
      store(MOVED, true);
      if (page && (answer.slugs || []).join(",") !== (page.dataset.listSlugs || "")) location.reload();
    }, () => {});
  } else {
    store(MOVED, true);
    if (page) fromPage();
    else if (kept.length && !counted()) store(STORE, []);   // the list was cleared, or has run out, since
  }
  paintLinks();
})();
