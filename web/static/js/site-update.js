/* Admin, Update the site (web/site_update.py): asks how the update or restart is going every five seconds while one is,
   one question at a time, and says so when the site cannot answer because it is switching over. */
(() => {
  const page = document.querySelector('[data-update]');
  if (!page) return;
  const away = page.querySelector('[data-away]');
  const again = 5000;
  let going = page.hasAttribute('data-going');
  const show = (section, run) => {
    section.dataset.state = run.state;
    if (run.state !== 'none') section.hidden = false;
    section.querySelector('[data-title]').textContent = run.title;
    section.querySelector('[data-detail]').textContent = run.detail;
    const bar = section.querySelector('progress');
    if (bar) { bar.value = run.percent; bar.hidden = !run.going; }
    const log = section.querySelector('[data-log]');
    if (log.textContent !== run.log) {
      const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
      log.textContent = run.log;
      log.hidden = !run.log;
      if (atEnd) log.scrollTop = log.scrollHeight;
    }
  };
  const look = async () => {
    const stop = new AbortController();
    const late = setTimeout(() => stop.abort(), 30000);
    try {
      const answer = await fetch(page.dataset.update, { signal: stop.signal, cache: 'no-store' });
      if (answer.redirected) { location.reload(); return; }   // signed out: the sign-in page
      if (!answer.ok) throw new Error(answer.status);
      const runs = await answer.json();
      away.hidden = true;
      page.querySelectorAll('[data-run]').forEach(section => show(section, runs[section.dataset.run]));
      const now = Object.values(runs).some(run => run.going);
      if (going && !now) { location.reload(); return; }       // the end: the new version, its log and the buttons
      going = now;
    } catch (error) {
      away.hidden = false;
    } finally {
      clearTimeout(late);
    }
    if (going) setTimeout(look, again);
  };
  page.querySelectorAll('[data-log]').forEach(log => { log.scrollTop = log.scrollHeight; });
  if (going) setTimeout(look, 1500);
})();
