// The reader's slots under the Crawler settings (admin/reader_panel.html): fetched again every 10 seconds while the
// page is open and in view, so the slots and their progress move without reloading the form, and anything typed in
// the settings above stays as it is. Without script the panel is as the page was loaded.
(() => {
  const panel = document.getElementById("reader-panel");
  const url = panel && panel.parentElement && panel.parentElement.dataset.panel;
  if (!url) return;
  const refresh = () => {
    if (document.hidden) return;
    fetch(url, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then((response) => (response.ok ? response.text() : null))
      .then((html) => {
        if (!html) return;
        const holder = document.createElement("div");
        holder.innerHTML = html;
        const fresh = holder.querySelector("#reader-panel");
        const now = document.getElementById("reader-panel");
        if (!fresh || !now) return;
        // A part folded away (details[data-keep]) stays folded through the refresh.
        now.querySelectorAll("details[data-keep]").forEach((part) => {
          const same = fresh.querySelector(`details[data-keep="${part.dataset.keep}"]`);
          if (same) same.open = part.open;
        });
        now.replaceWith(fresh);
      })
      .catch(() => {});
  };
  setInterval(refresh, 10000);
})();
