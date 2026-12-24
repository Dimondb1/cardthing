#!/usr/bin/env bash
# One-shot install on a fresh Ubuntu 22.04 or 24.04 server.
#
#   curl -fsSL https://raw.githubusercontent.com/Dimondb1/cardthing/claude/compassionate-edison-aot3li/deploy/install.sh | sudo bash -s ripraptor.com ripraptor.co.uk
#
# The first address is the site. Any after it are other domains the owner holds that point at this server: each
# (and its www.) forwards permanently to the first, so a visitor who types one lands on the site.
#
# Installs Python, Caddy (automatic HTTPS), clones the site to /srv/ripraptor,
# sets it up, starts it and the background reader, and schedules the hourly
# fallback. Run it again to update to the latest code.
set -euo pipefail
# The address as typed, checked before anything is changed: a web address is letters, numbers, dots and hyphens. On
# 26 Nov 2026 an update typed with a stray "~" after it wrote the web server's settings for "ripraptor.com~", and every
# visitor was served a blank page until the file was mended by hand.
DOMAIN="$(printf '%s' "${1:?Usage: install.sh yourdomain.com}" | tr 'A-Z' 'a-z')"
WEB_ADDRESS='^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$'
if [[ ! "$DOMAIN" =~ $WEB_ADDRESS ]]; then
  echo "Stopped before changing anything: \"$1\" is not a web address. Type it as ripraptor.com, with nothing after it." >&2
  exit 1
fi
# Other domains, forwarded to the site. Until 28 Nov 2026 only the site's own address was named to the web server,
# so https://ripraptor.co.uk, whose DNS points here, got no certificate and every browser showed a connection error.
ALSO=()
for other in "${@:2}"; do
  other="$(printf '%s' "$other" | tr 'A-Z' 'a-z')"
  if [[ ! "$other" =~ $WEB_ADDRESS || "$other" == "$DOMAIN" || "$other" == www.* ]]; then
    echo "Stopped before changing anything: \"$other\" is not another web address. Type it as ripraptor.co.uk, without www." >&2
    exit 1
  fi
  ALSO+=("$other")
done
REPO="https://github.com/Dimondb1/cardthing.git"
BRANCH="${BRANCH:-claude/compassionate-edison-aot3li}"
DIR=/srv/ripraptor

# One update at a time: a second, from the console or from Admin's Update the site page, stops here. The lock goes
# when this script ends, however it ends.
exec 9> /run/ripraptor-update.lock
if ! flock -n 9; then echo "An update is already running. Nothing was started." >&2; exit 1; fi
# Where the update has got to, for the console and for the progress bar in Admin (web/site_update.py reads these lines).
STEPS=10
step() { echo "== Step $1 of $STEPS: $2"; }

step 1 "Getting the server ready"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
# Caddy comes from Ubuntu's own repository: the signing key on Caddy's
# third-party repository expired and apt then refuses it.
rm -f /etc/apt/sources.list.d/caddy-stable.list
apt-get update -qq
apt-get install -y -qq git python3 python3-venv python3-pip curl caddy >/dev/null

# Ubuntu's own updates install themselves each night (unattended-upgrades): its security fixes and its
# ordinary fixes (-updates), so a hole found in the system is closed without anyone logging in and the
# ordinary ones do not pile up. They install at 02:10 and, only when one needs it (a kernel fix), the
# server restarts at 02:40, about a minute offline, the site and the reader starting again by themselves.
# The owner, 23 Nov 2026, with 23 updates waiting and a restart pending: "All updates + night restart".
# 02:40 is the quietest minute of the crontab: after the backup (00:40), before the delivery checks
# (03:30 on Sundays, 04:30 daily, up to 50 minutes each). The server keeps UTC.
apt-get install -y -qq unattended-upgrades >/dev/null
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'APT'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT
cat > /etc/apt/apt.conf.d/52ripraptor-upgrades <<'APT'
Unattended-Upgrade::Allowed-Origins:: "${distro_id}:${distro_codename}-updates";
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "02:40";
APT
mkdir -p /etc/systemd/system/apt-daily-upgrade.timer.d
cat > /etc/systemd/system/apt-daily-upgrade.timer.d/ripraptor.conf <<'TIMER'
[Timer]
OnCalendar=
OnCalendar=*-*-* 02:10
RandomizedDelaySec=0
TIMER
systemctl daemon-reload 2>/dev/null || true
systemctl restart apt-daily-upgrade.timer 2>/dev/null || true
systemctl enable -q --now unattended-upgrades 2>/dev/null || true

# Firewall: from outside, only the web (80, and 443 over TCP and UDP for HTTP/3) and SSH answer. The site
# listens on 127.0.0.1 alone already; this keeps it so for anything installed later. SSH is allowed before
# the firewall goes on, on 22 and on any port its settings name, so the way in is never shut. A server
# that cannot run one (some containers) is told so, and the update carries on.
{
  apt-get install -y -qq ufw >/dev/null &&
  for port in 22 $(sshd -T 2>/dev/null | awk '$1 == "port" {print $2}'); do ufw allow "$port/tcp" >/dev/null; done &&
  ufw allow 80/tcp >/dev/null && ufw allow 443/tcp >/dev/null && ufw allow 443/udp >/dev/null &&
  ufw --force enable >/dev/null
} || echo "Could not turn on the firewall; carrying on without it."

# Swap: a 1 GB server with none has nowhere to go when memory runs out, so the kernel kills a
# process outright. On 14 Oct 2026 it killed the site's gunicorn (the reader, both web workers and
# cron jobs at once). With a 1 GB swap file it moves idle memory to disk instead. swappiness 10
# keeps it to that: the site stays in memory while there is room. Made once; existing swap is kept.
# A server that cannot have swap (some containers) is told so, and the update carries on.
if [ -z "$(swapon --show --noheadings 2>/dev/null)" ]; then
  {
    if [ ! -f /swapfile ]; then
      fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null
    fi && swapon /swapfile && { grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab; }
  } || echo "Could not turn on a swap file; carrying on without one."
fi
echo 'vm.swappiness=10' > /etc/sysctl.d/90-ripraptor.conf
sysctl -q -p /etc/sysctl.d/90-ripraptor.conf || true

id -u ripraptor >/dev/null 2>&1 || useradd --system --home "$DIR" --shell /usr/sbin/nologin ripraptor

step 2 "Downloading the new version"
# Root and ripraptor (the account the site, the reader and the cron jobs run as) are kept apart by who owns what.
# Everything root runs or reads here belongs to root, and ripraptor can only read it: the code, its history (.git),
# the Python packages (.venv) and the settings (.env, which ripraptor reads through its group). ripraptor writes only
# its data: /var/lib/ripraptor (the database, the cache, saved keys, backups), media (uploaded pictures) and
# staticfiles (collectstatic's copy). Every manage.py step below runs as ripraptor (site), never as root. Until
# 24 Nov 2026 the whole folder belonged to ripraptor and root ran its .venv and shell-read its .env on every update,
# so a break-in to the site could have become root at the next update (the security audit).
# A checkout whose history or packages belonged to ripraptor has both made again, once, by root: nothing that
# account could have changed is ever run as root. Root's old exception for it (safe.directory) goes too.
git config --global --fixed-value --unset-all safe.directory "$DIR" >/dev/null 2>&1 || true
FRESH_VENV=0
if [ -d "$DIR" ]; then
  if [ -e "$DIR/.git" ] && [ "$(stat -c %u "$DIR/.git")" != 0 ]; then rm -rf "${DIR:?}/.git"; fi
  if [ ! -d "$DIR/.venv" ] || [ "$(stat -c %u "$DIR/.venv")" != 0 ]; then FRESH_VENV=1; fi
  # A link ripraptor may have left where a file root writes goes, or where its own folders go, is never followed.
  if [ -L "$DIR/.env" ]; then echo "$DIR/.env is a link, not a file. Stopping: look at it before updating."; exit 1; fi
  for kept in media staticfiles; do if [ -L "$DIR/$kept" ]; then rm -f "${DIR:?}/$kept"; fi; done
  find "$DIR" -xdev \( -path "$DIR/media" -o -path "$DIR/staticfiles" \) -prune -o -exec chown -h root:root {} +
  find "$DIR" -xdev \( -path "$DIR/media" -o -path "$DIR/staticfiles" \) -prune -o ! -type l -exec chmod go-w {} +
  if [ -f "$DIR/.env" ]; then chown root:ripraptor "$DIR/.env" && chmod 640 "$DIR/.env"; fi
fi
if [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch -q origin "$BRANCH" && git -C "$DIR" checkout -q "$BRANCH" && git -C "$DIR" reset -q --hard "origin/$BRANCH"
elif [ -d "$DIR" ]; then
  git -C "$DIR" init -q
  git -C "$DIR" remote add origin "$REPO"
  git -C "$DIR" fetch -q origin "$BRANCH"
  git -C "$DIR" checkout -q -f -B "$BRANCH" "origin/$BRANCH"
else
  git clone -q --branch "$BRANCH" "$REPO" "$DIR"
  FRESH_VENV=1
fi
cd "$DIR"
# The packages are run as python -m (pip, gunicorn), never by a script's own first line, so a folder made beside the
# old one and then moved into its place works: the running site keeps its packages until it is restarted below.
if [ "$FRESH_VENV" = 1 ]; then
  rm -rf .venv-new .venv-old
  python3 -m venv .venv-new
  .venv-new/bin/python -I -m pip install -q -r requirements.txt
  if [ -e .venv ]; then mv .venv .venv-old; fi
  mv .venv-new .venv
  rm -rf .venv-old
else
  .venv/bin/python -I -m pip install -q -r requirements.txt
fi
# Python cannot save its compiled copies in a folder ripraptor cannot write, so root makes them once per update and
# every process starts as quickly as before.
python3 -I -m compileall -q -j 0 manage.py ripraptor catalogue content web inbox guides twostep >/dev/null

if [ ! -f .env ]; then
  SECRET=$(python3 -I -c "import secrets; print(secrets.token_urlsafe(50))")
  (umask 077 && cat > .env <<ENV
DJANGO_DEBUG=0
DJANGO_SECRET_KEY=$SECRET
DJANGO_ALLOWED_HOSTS=$DOMAIN,www.$DOMAIN
DJANGO_CSRF_TRUSTED_ORIGINS=https://$DOMAIN,https://www.$DOMAIN
DJANGO_SQLITE_PATH=/var/lib/ripraptor/db.sqlite3
RIPRAPTOR_USE_FEED_IMAGES=1
RIPRAPTOR_GEOIP_DB=/var/lib/ripraptor/dbip-country.mmdb
ENV
  )
fi
grep -q RIPRAPTOR_GEOIP_DB .env || echo "RIPRAPTOR_GEOIP_DB=/var/lib/ripraptor/dbip-country.mmdb" >> .env
# Pre-order emails go only to alerts asked for from this install on, when the form first promised them.
# Written once, so a later update never moves the cut-off and an earlier subscriber never hears about pre-orders.
grep -q RIPRAPTOR_PREORDER_ALERTS_FROM .env || echo "RIPRAPTOR_PREORDER_ALERTS_FROM=$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" >> .env
# A server with under 1.5 GB of memory runs two background reader jobs at once instead of three, so
# the reader stays under its memory limit beside the site. A "1 GB" server reports about 960 MB, which
# the old 900 MB line missed. Written once; a value set by hand stays. A server resized to 1.5 GB or more
# since loses the 2 written for it, so its reader runs three jobs at the next update.
[ "$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)" -lt 1500000 ] || sed -i '/^RIPRAPTOR_WORKER_THREADS=2$/d' .env
grep -q RIPRAPTOR_WORKER_THREADS .env || { [ "$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)" -lt 1500000 ] && echo "RIPRAPTOR_WORKER_THREADS=2" >> .env || true; }
# The Google Analytics id the site used until 30 Oct 2026 reached no stream of the owner's: a copy of it in .env
# would keep sending there, so it goes and the site's default (settings.py) applies.
sed -i '/^RIPRAPTOR_GA_ID=G-LGFBHYP6JC$/d' .env
# Root reads the few settings it needs from .env as text, and never runs it as a script.
env_value() { sed -n "s/^$1=//p" .env | tail -n 1 | sed -e 's/^["'"'"']//' -e 's/["'"'"']$//'; }
# The site refuses to start with .env.example's stand-in key, or one under 50 characters (ripraptor/settings.py), so
# such a key is replaced here with a long random one. Signed links already sent stop working and staff sign in again.
KEY="$(env_value DJANGO_SECRET_KEY)"
if [ "$KEY" = replace-with-a-long-random-string ] || [ "${#KEY}" -lt 50 ] || [ "$(printf '%s' "$KEY" | fold -w1 | sort -u | wc -l)" -lt 5 ]; then
  sed -i '/^DJANGO_SECRET_KEY=/d' .env
  echo "DJANGO_SECRET_KEY=$(python3 -I -c "import secrets; print(secrets.token_urlsafe(50))")" >> .env
  echo "The secret key in .env was the example one or too short, so a new one was written. Staff sign in again."
fi
unset KEY
chown root:ripraptor .env && chmod 640 .env
# Every manage.py step runs as ripraptor, with .env loaded by ripraptor's own shell.
# Each step waits up to five minutes for the database (RIPRAPTOR_DB_WAIT; ripraptor/database.py), where the website and
# the scheduled jobs wait 20 seconds: on 21 Dec 2026 the update stopped with "database is locked" while a scheduled job
# was writing.
site() { sudo -u ripraptor bash -c 'cd "$0" && set -a && . ./.env && set +a && export RIPRAPTOR_DB_WAIT=300 && exec "$@"' "$DIR" "$@"; }

# ripraptor's own folders. The cache the web app and every cron command share (RIPRAPTOR_CACHE_DIR's default) must
# be ripraptor's: a folder the site cannot write falls back to a cache per process. chown -R changes a link itself,
# never what it points to.
mkdir -p /var/lib/ripraptor media staticfiles
chown -R ripraptor:ripraptor /var/lib/ripraptor media staticfiles
sudo -u ripraptor mkdir -p /var/lib/ripraptor/cache /var/lib/ripraptor/backups
RIPRAPTOR_CACHE_DIR="$(env_value RIPRAPTOR_CACHE_DIR)"
step 3 "Copying the database, in case it is needed"
# A spreadsheet being made (manage.py data_files, which the site starts) holds this lock until its run
# ends, at most 25 minutes. Wait for it, so the restart below never stops a file part way and the
# database is not shrunk or migrated under it. As ripraptor, so the lock file stays the runner's.
DATA_LOCK="${RIPRAPTOR_CACHE_DIR:-/var/lib/ripraptor/cache}/data-files.lock"
if [ -f "$DATA_LOCK" ]; then
  sudo -u ripraptor timeout 1800 flock "$DATA_LOCK" true || echo "A spreadsheet is still being made; carrying on."
fi
# First shrink the database (old import records once filled the disk), so the copy below copies only
# what is in use. Then a copy of the database before any change, so an update can be rolled back.
# backup_db uses SQLite's own backup, which is safe while the site is running; cp is not (it misses
# the -wal file). It makes room first and stops, changing nothing, if there is still not enough.
# The newest five copies are kept in /var/lib/ripraptor/backups/.
# Only when this update changes the database (a migration is waiting) or the newest copy is over six hours old: both
# steps run the processors hard for minutes, and on 9 Dec 2026 an evening of updates met the hourly tidy and held the
# server at 100% (the owner: "The site is fucked please help"). The nightly copy (cron, 00:40) runs whatever happens.
if [ -f /var/lib/ripraptor/db.sqlite3 ]; then
  RECENT_COPY="$(find /var/lib/ripraptor/backups -maxdepth 1 -name 'db.sqlite3.*.bak' -mmin -360 2>/dev/null | head -n 1)"
  NEEDS_COPY=yes
  site .venv/bin/python manage.py migrate --check >/dev/null 2>&1 && [ -n "$RECENT_COPY" ] && NEEDS_COPY=no
  if [ "$NEEDS_COPY" = yes ]; then
    site .venv/bin/python manage.py compact_db
    site .venv/bin/python manage.py backup_db --keep 5
  else
    echo "No database change and a copy from the last six hours: no new copy made."
  fi
fi
# Keep the import log to a fixed size: four weekly files, each cut at 50 MB.
cat > /etc/logrotate.d/ripraptor <<'ROTATE'
/var/log/ripraptor-import.log {
    weekly
    maxsize 50M
    rotate 4
    compress
    missingok
    notifempty
    copytruncate
}
ROTATE
step 4 "Updating the database"
site .venv/bin/python manage.py migrate -v0
# Football cards became Sports cards at /games/sports-cards/, filed by product line (catalogue/sports.py). The
# address moves before the language and type steps below read it, with the background reader stopped first so
# its old code never meets the new address (it is started again at the end). The old pages send visitors on.
# The reader's safety net (deploy/heal.sh), in place before the reader is stopped: root's cron starts the reader within
# five minutes whenever it is found not running, whatever became of this script. It holds off only while the mark
# below is fresh (kept so every half minute while this script runs), so an update that hangs or is killed outright
# (which no trap survives) costs a few minutes of reading at most, not a night. On 21 Nov 2026 the reader stayed stopped from 18:15 until the owner looked the
# next morning: "This needs to self heal or recover or not break as much".
install -m 755 deploy/heal.sh /usr/local/sbin/ripraptor-heal
printf '%s\n' 'PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin' '*/5 * * * * root /usr/local/sbin/ripraptor-heal' > /etc/cron.d/ripraptor-heal
chmod 644 /etc/cron.d/ripraptor-heal
# The Update the site page's buttons (deploy/control.sh): the folder the site asks in, the logs it reads, what to
# update to, and the two watchers. In place before the site is restarted, so its new unit can write to the folder.
install -m 755 deploy/control.sh /usr/local/sbin/ripraptor-control
printf '%s\n' "$BRANCH" "$DOMAIN" "${ALSO[@]}" > /etc/ripraptor-update.conf
chmod 644 /etc/ripraptor-update.conf
echo 'd /run/ripraptor-control 0770 root ripraptor -' > /etc/tmpfiles.d/ripraptor-control.conf
install -d -m 770 -o root -g ripraptor /run/ripraptor-control
install -d -m 750 -o root -g ripraptor /var/log/ripraptor-update
cp deploy/ripraptor-control@.path deploy/ripraptor-control@.service /etc/systemd/system/
{ systemctl daemon-reload && systemctl enable -q --now ripraptor-control@update.path ripraptor-control@restart.path; } \
  || echo "The buttons on Admin's Update the site page could not be set up; carrying on."
touch /run/ripraptor-updating
# While this script lives the mark is kept fresh, and the safety net holds off only while it is a few minutes old
# (heal.sh HOLD_MINUTES): an update killed outright, which no trap survives, now costs a few minutes of reading, not
# twenty. On 1 Dec 2026 two updates in a row ended that way and the reader was stopped for 25 minutes each time.
UPDATE_PID=$$
( while kill -0 "$UPDATE_PID" 2>/dev/null && [ -e /run/ripraptor-updating ]; do touch /run/ripraptor-updating; sleep 30; done ) </dev/null >/dev/null 2>&1 9>&- &
systemctl stop ripraptor-worker 2>/dev/null || true
# Whatever ends this script from here (a step that fails, the console closed or reconnected, Ctrl+C), the reader
# starts again on the way out: it is only started at the very end otherwise. On 18 Nov 2026 an update cut short
# after this point left it stopped overnight, with only the hourly fallback reading the shops. On a normal finish
# it is already running by then and this only takes the mark away.
# A stop after the new static files are collected restarts the web server too (WEB_BEHIND), so it and the reader
# never run different versions for long. On 20 Dec 2026 the web server was still the old version after the new static
# files were in: pages the new code kept named the new stylesheet, which it could not send, and they showed unstyled
# (web.pagecache.static_version now keeps each version's pages apart as well).
WEB_BEHIND=0
trap 'rm -f /run/ripraptor-updating; if [ "${WEB_BEHIND:-0}" = 1 ]; then systemctl try-restart ripraptor 2>/dev/null || true; fi; systemctl start ripraptor-worker 2>/dev/null || true' EXIT
# Every step while the reader is stopped has a time limit: one that hangs is ended, which ends the script and starts
# the reader on the way out, where before it would have waited for ever with the reader stopped.
STEP="timeout -k 30 900"
step 5 "Tidying the products"
site $STEP .venv/bin/python manage.py file_sports_cards
site $STEP .venv/bin/python manage.py backfill_restocks >/dev/null
site $STEP .venv/bin/python manage.py set_languages >/dev/null
site $STEP .venv/bin/python manage.py set_types >/dev/null
# The category copy the owner was given (14 Dec 2026), for the pages that have none yet. Never changes one that has.
site $STEP .venv/bin/python manage.py load_category_copy >/dev/null || true
# The guides written for the owner (guides/data), published once each. Never changes one already there.
site $STEP .venv/bin/python manage.py load_guides || true
# Banner pictures uploaded before 22 Dec 2026 made the size they are drawn (new ones are when saved). Before the
# pages are built, so they name the small files.
site $STEP .venv/bin/python manage.py shrink_banners || true
site $STEP .venv/bin/python manage.py collectstatic --noinput -v0
WEB_BEHIND=1
site $STEP .venv/bin/python manage.py setup_shops
# The priority list's first shop (the owner, 16 Dec 2026: Zatu Games, "way behind and an affiliate"): read every hour,
# first in line. Only until the owner has decided for the shop on Crawl health; after that this changes nothing.
site $STEP .venv/bin/python manage.py priority_shops zatu || true
# Products added by hand rather than by a shop read, so they are on the site before any shop lists them. Tried again
# a minute later if it fails, and never the end of the update: the next update loads them (21 Dec 2026, "database is
# locked" here stopped the update with every step after it undone).
site $STEP .venv/bin/python manage.py import_products catalogue/data/union_arena.csv >/dev/null \
  || { sleep 60; site $STEP .venv/bin/python manage.py import_products catalogue/data/union_arena.csv >/dev/null; } \
  || echo "The hand-added products were not loaded this time; the next update loads them."
[ -f /var/lib/ripraptor/dbip-country.mmdb ] || site $STEP .venv/bin/python manage.py fetch_geoip || true

step 6 "Checking prices and pack counts"
# Scripts that ran our pages left out of people and clicks (catalogue/automated.py), now rather than at the hour, so
# the deals rails and the stock checks stop following them at once.
site timeout -k 30 600 .venv/bin/python manage.py classify_visits || true
# Each product's Price check for lists (the Fairest price sort, the gauge on cards), now rather than at the hour.
site timeout -k 30 600 .venv/bin/python manage.py refresh_price_checks || true
# How many packs, and cards a pack, each product holds, from the shops' descriptions: now rather than at the hour.
# Both before the cached lists are emptied and built again below, so the home rows and Cheapest per card read them.
site timeout -k 30 600 .venv/bin/python manage.py refresh_contents || true

cp deploy/ripraptor.service /etc/systemd/system/ripraptor.service
systemctl daemon-reload
systemctl enable -q --now ripraptor
# The new version's lists and pages are built before the site switches to it, in a cache folder of this update's own
# (ripraptor/caching.py), while the old version still answers from its own. New code must never read what old code
# kept, so until 21 Dec 2026 the site was restarted, the cache emptied and only then every list and page built again:
# for those minutes each visitor's page was built from nothing beside the update's own work. The owner's server log
# of that day: the site's address check waited 30 seconds and pages took over a second for twenty minutes ("it feels
# like it runs like shit"). At low priority, so the pages the old version is still asked for come first. A failure
# leaves the lists to the first visitors and the five-minute job, as before.
step 7 "Building the new pages"
RELEASE="$(date -u +%Y%m%d-%H%M%S)"
site env RIPRAPTOR_CACHE_RELEASE="$RELEASE" nice -n 10 $STEP .venv/bin/python manage.py warm_pages || true
# Every process started from now uses this update's folder: the web server restarted on the next line, each
# scheduled job, and the reader when it starts again below.
SWITCHED=1
site $STEP .venv/bin/python manage.py cache_release use "$RELEASE" || SWITCHED=0
step 8 "Switching the site to the new version"
systemctl restart ripraptor
WEB_BEHIND=0
git log -1 --format='%h|%cI|%s' > /var/log/ripraptor-update/version || true
if [ "$SWITCHED" = 1 ]; then
  # What the old version kept is deleted now that it has stopped: nothing reads it again.
  site $STEP .venv/bin/python manage.py cache_release prune || true
else
  # The release could not be named, so the new code is reading the old version's folder: empty it once the old
  # workers have stopped (clearing before the restart would let them refill it), then build the lists, as every
  # update did before.
  site $STEP .venv/bin/python manage.py shell -c 'from django.core.cache import cache; cache.clear()'
  site $STEP .venv/bin/python manage.py warm_pages || true
fi
# The first weekly price wrap, when there is none yet; cron publishes the next each Monday. A failure leaves it to cron.
site $STEP .venv/bin/python manage.py publish_weekly_wrap --first || true
# The Fair-Price Index's basket, chosen by its rule when there is none, so it is fixed from the first day of the stock
# record; cron looks each morning and publishes each month once it is over. A failure leaves it to cron.
site $STEP .venv/bin/python manage.py fair_price_index || true
# Cardmarket's catalogue and prices, once, when none are held yet, so matching can start without waiting for the
# daily read at 6:44. A failure leaves it to that read.
site .venv/bin/python manage.py shell -c 'from catalogue.models import CardmarketProduct; raise SystemExit(0 if CardmarketProduct.objects.exists() else 1)' || site timeout -k 30 900 .venv/bin/python manage.py import_cardmarket || true

step 9 "Setting up the web server and the scheduled jobs"
# Uploaded pictures (media/: game icons, banners, set logos, card pictures) are handed out by Caddy itself, not by
# the two web workers. The owner, 22 Dec 2026, of the games' logos: "they are loading slowly". A page asks for 60 to
# 90 of them, and each one waited its turn behind the pages the workers were building. A file that is not there, a
# folder and anything outside media/ still go to Django, which answers as before. Caddy must be able to read the
# files: if it cannot, or these lines do not pass its own check, they are left out and Django serves them as before.
chmod -R a+rX "$DIR/media" 2>/dev/null || true
MEDIA_SAMPLE="$(find "$DIR/media" -type f -print -quit 2>/dev/null || true)"
MEDIA_BLOCK=""
if id caddy >/dev/null 2>&1 && sudo -u caddy test -x "$DIR/media" \
    && { [ -z "$MEDIA_SAMPLE" ] || sudo -u caddy test -r "$MEDIA_SAMPLE"; }; then
  MEDIA_BLOCK="    # media-start
    @media {
        path /media/*
        file {
            root $DIR
        }
    }
    handle @media {
        root * $DIR
        header Cache-Control \"public, max-age=604800\"
        header X-Content-Type-Options nosniff
        header Content-Security-Policy \"default-src 'none'; style-src 'unsafe-inline'; sandbox\"
        file_server
    }
    # media-end"
fi

# One address for the site: www. sends visitors and Google to the same page without it, permanently.
# Serving both made Google index the whole site twice and split each page's standing between them.
# The other domains forward the same way, each named with its http:// address so it takes one hop, not two.
FORWARDED="www.$DOMAIN, http://www.$DOMAIN"
for other in "${ALSO[@]}"; do
  FORWARDED="$FORWARDED, $other, www.$other, http://$other, http://www.$other"
done
cat > /etc/caddy/Caddyfile <<CADDY
$FORWARDED {
    redir https://$DOMAIN{uri} permanent
}
$DOMAIN {
    # The largest upload is a 10 MB spreadsheet; a bigger body is refused here, before a web worker reads it.
    request_body {
        max_size 25MB
    }
${MEDIA_BLOCK:-}
    handle {
        reverse_proxy 127.0.0.1:8000
    }
    encode gzip
}
CADDY
if [ -n "${MEDIA_BLOCK:-}" ] && ! caddy adapt --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; then
  sed -i '/# media-start/,/# media-end/d' /etc/caddy/Caddyfile
fi
systemctl enable -q --now caddy
systemctl reload caddy

# The background reader reads the shops all day (see below). The cron lines are the floor under it:
# the hourly import and the ten-minute stock watch do nothing while its heartbeat is younger than 30
# minutes (--if-worker-dead 30), and read the shops whose turn has come when it is not running. The
# hourly import waits up to 30 minutes for the import lock rather than skipping, so the 10-minute
# stock watcher (which fires at the same minute and skips while the lock is held) can never crowd it
# out. tidy_all runs at five past on its own lock and then waits up to 30 minutes for the import
# lock, so it never merges or moves products while a shop read is saving offers. Only its second part (--part products) holds
# the lock, at the website's own priority (RIPRAPTOR_NICE=0) so the other jobs, which share cron's ceiling with it,
# do not leave shop reads waiting on it; what can be judged first (--part ready) and the rest (--part rest) run with the
# lock free, beside the reads. The second part runs every three hours (tidy_all PRODUCTS_EVERY): --part ready fails in the
# hours between, so its && stops it. The stock alerts
# (every 10 minutes), the drop reminders (every 15, at 9 past, on their own lock) and the search alerts (every 15,
# at 4 past, on their own lock) never depend on the reader, the Claude judge looks every 5 minutes on its own lock and does nothing
# until the owner saves a key and switches it on in Things to check, check_worker logs whether the reader is alive (and tells the owner,
# at most once a day, when it has stopped or never starts), and backup_db keeps five nightly copies.
# refresh_set_logos runs at 05:45 on its own lock: it downloads set logos waiting or due a weekly check, from
# approved logo sources only, ten seconds apart (catalogue/set_logos.py).
# indexnow runs hourly at 25 past on its own lock: it sends the product pages that changed to Bing and the other
# IndexNow search engines (catalogue/indexnow.py).
# read_barcodes runs hourly at 35 past on its own lock: for a few minutes it reads Shopify shops' barcodes from each
# product's own data, one request a second to a shop at most (catalogue/shop_barcodes.py).
# tidy_referrals runs hourly at 55 past on its own lock: it retries refer a friend address emails and deletes
# details the offer no longer needs (see the Terms page).
# warm_pages --due runs at 1 past the fives on its own lock: it builds the cached page lists again when an
# import or an edit cleared them or they are nearly expired. The reader only asks for one sooner (an owner's edit, a
# missing list), in a process of its own.
# The alerts start at 3 past the tens and the judge at 2 past the fives, so no more than two of these
# Django processes start in the same minute: on 14 Oct 2026 three at once beside the reader and the
# site ran a 1 GB server out of memory.
# Every command runs at a lower priority than the website (RIPRAPTOR_NICE, read as each command starts), so a visitor's
# page is served first when a scheduled job and the website both want a processor.
# Every command runs under timeout, set to its budget plus five minutes: a command that hangs
# while holding a lock would otherwise make every later run behind it give up silently.
# The snapshot, the delivery check and tidy_all put timeout inside flock, so time spent waiting
# for a long import does not use up their limit.
# The delivery check reads every shop's charges on Sundays at 3:30, and at 4:30 every day the shops whose
# standard charge is still unknown, waiting up to 30 minutes for the import lock and otherwise trying the next day.
# Card prices (catalogue/card_prices.py): every 5 minutes from 3 past, on its own lock, read_card_prices reads what is
# due and says nothing otherwise: Cardmarket's sealed catalogue, price guide and chase cards each morning from 6:44
# (after Cardmarket's own early update) or when Crawler settings' Read card prices now was tapped, and the chase cards'
# pictures still waiting, each hour. Outside the background reader, whose processor share reading shops fills. Claude
# matches them to our products every 15 minutes from 7 past, on its own lock so it never waits behind the judge.
# Claude looks for the RRPs of products without one daily at 7:15, on its own lock (find_rrps).
# The weekly price wrap (web/weekly.py) is published every Monday at 7:14, a minute no other job starts in.
# deploy/crontab carries the same lines; catalogue/tests_ops.py fails when they differ.
echo "PYTHONUNBUFFERED=1
RIPRAPTOR_NICE=10
0 * * * *  cd $DIR && set -a && . ./.env && set +a && timeout -k 60 3300 .venv/bin/python manage.py import_prices --due --if-worker-dead 30 --lock 1800 >> /var/log/ripraptor-import.log 2>&1
5 * * * *  cd $DIR && set -a && . ./.env && set +a && flock -n /tmp/ripraptor-tidy.lock sh -c 'RIPRAPTOR_NICE=0 timeout -k 60 1500 .venv/bin/python manage.py tidy_all --part ready && RIPRAPTOR_NICE=0 flock -w 1800 /tmp/ripraptor-import.lock timeout -k 60 1500 .venv/bin/python manage.py tidy_all --part products; timeout -k 60 1500 .venv/bin/python manage.py tidy_all --part rest' >> /var/log/ripraptor-import.log 2>&1
15 0 * * * cd $DIR && set -a && . ./.env && set +a && flock /tmp/ripraptor-import.lock timeout -k 60 1800 .venv/bin/python manage.py snapshot_daily_prices >> /var/log/ripraptor-import.log 2>&1
30 3 * * 0 cd $DIR && set -a && . ./.env && set +a && flock /tmp/ripraptor-import.lock timeout -k 60 3000 .venv/bin/python manage.py check_delivery --apply >> /var/log/ripraptor-import.log 2>&1
30 4 * * * cd $DIR && set -a && . ./.env && set +a && flock -w 1800 /tmp/ripraptor-import.lock timeout -k 60 3000 .venv/bin/python manage.py check_delivery --apply --unknown >> /var/log/ripraptor-import.log 2>&1
*/10 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 540 flock -n /tmp/ripraptor-import.lock .venv/bin/python manage.py watch_stock --if-worker-dead 30 >> /var/log/ripraptor-import.log 2>&1
3-59/10 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 540 flock -n /tmp/ripraptor-alerts.lock .venv/bin/python manage.py send_stock_alerts >> /var/log/ripraptor-import.log 2>&1
9-59/15 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 540 flock -n /tmp/ripraptor-drops.lock .venv/bin/python manage.py send_drop_alerts >> /var/log/ripraptor-import.log 2>&1
4-59/15 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 540 flock -n /tmp/ripraptor-search-alerts.lock .venv/bin/python manage.py send_search_alerts >> /var/log/ripraptor-import.log 2>&1
4-59/5 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 240 flock -n /tmp/ripraptor-server-alerts.lock .venv/bin/python manage.py check_alerts >> /var/log/ripraptor-import.log 2>&1
8-58/10 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 300 flock -n /tmp/ripraptor-discord.lock .venv/bin/python manage.py post_discord >> /var/log/ripraptor-import.log 2>&1
2-59/5 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 900 flock -n /tmp/ripraptor-judge.lock .venv/bin/python manage.py judge_checks >> /var/log/ripraptor-import.log 2>&1
51 6 * * * cd $DIR && set -a && . ./.env && set +a && flock -w 1200 /tmp/ripraptor-judge.lock timeout -k 30 1200 .venv/bin/python manage.py check_set_retail >> /var/log/ripraptor-import.log 2>&1
3-59/5 * * * * cd $DIR && set -a && . ./.env && set +a && flock -n /tmp/ripraptor-cards.lock timeout -k 60 2700 .venv/bin/python manage.py read_card_prices >> /var/log/ripraptor-import.log 2>&1
7-59/15 * * * * cd $DIR && set -a && . ./.env && set +a && flock -n /tmp/ripraptor-cardmarket.lock timeout -k 30 840 .venv/bin/python manage.py match_cardmarket >> /var/log/ripraptor-import.log 2>&1
6-59/10 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 540 flock -n /tmp/ripraptor-pages.lock .venv/bin/python manage.py check_new_pages >> /var/log/ripraptor-import.log 2>&1
15 7 * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 1800 flock -n /tmp/ripraptor-rrp.lock .venv/bin/python manage.py find_rrps >> /var/log/ripraptor-import.log 2>&1
20 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 600 .venv/bin/python manage.py check_worker >> /var/log/ripraptor-import.log 2>&1
40 0 * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 60 1800 .venv/bin/python manage.py backup_db --keep 5 >> /var/log/ripraptor-import.log 2>&1
45 4 5 * * cd $DIR && set -a && . ./.env && set +a && timeout -k 60 1800 .venv/bin/python manage.py fetch_geoip >> /var/log/ripraptor-import.log 2>&1
55 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 600 flock -n /tmp/ripraptor-refer.lock .venv/bin/python manage.py tidy_referrals >> /var/log/ripraptor-import.log 2>&1
25 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 300 flock -n /tmp/ripraptor-indexnow.lock .venv/bin/python manage.py indexnow >> /var/log/ripraptor-import.log 2>&1
45 5 * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 900 flock -n /tmp/ripraptor-logos.lock .venv/bin/python manage.py refresh_set_logos >> /var/log/ripraptor-import.log 2>&1
35 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 600 flock -n /tmp/ripraptor-barcodes.lock .venv/bin/python manage.py read_barcodes >> /var/log/ripraptor-import.log 2>&1
1-59/5 * * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 240 flock -n /tmp/ripraptor-warm.lock .venv/bin/python manage.py warm_pages --due >> /var/log/ripraptor-import.log 2>&1
14 7 * * 1 cd $DIR && set -a && . ./.env && set +a && timeout -k 30 900 .venv/bin/python manage.py publish_weekly_wrap >> /var/log/ripraptor-import.log 2>&1
45 6 * * * cd $DIR && set -a && . ./.env && set +a && timeout -k 30 600 flock -n /tmp/ripraptor-index.lock .venv/bin/python manage.py fair_price_index >> /var/log/ripraptor-import.log 2>&1" | crontab -u ripraptor -

# The scheduled jobs' processor ceiling. They run under cron, so the ceiling is on cron's service: together they never
# use more than this much of one processor (60%, under a third of a server with two, unless .env says otherwise), and
# when they and the website both want a processor the website gets about five times their share. The owner, 16 Dec
# 2026, with scheduled jobs at 47% of both processors, the reader held and pages slow: "cap CPU ... scheduled work is
# starving reader". RIPRAPTOR_JOBS_CPU_PERCENT is a whole number of percent of one processor, 10 to 400; anything
# else counts as 60. Set at once and kept across restarts; an update never fails for it.
JOBS_CPU="$(env_value RIPRAPTOR_JOBS_CPU_PERCENT)"
case "$JOBS_CPU" in
  ''|*[!0-9]*) JOBS_CPU=60 ;;
  *) if [ "$JOBS_CPU" -lt 10 ] || [ "$JOBS_CPU" -gt 400 ]; then JOBS_CPU=60; fi ;;
esac
if systemctl cat cron.service >/dev/null 2>&1; then
  systemctl set-property cron.service "CPUQuota=${JOBS_CPU}%" CPUWeight=20 \
    || echo "The scheduled jobs' processor ceiling could not be set; carrying on."
fi
touch /var/log/ripraptor-import.log && chown ripraptor /var/log/ripraptor-import.log

step 10 "Starting the shop reader"
# The background reader. A shop never read before has no next read, so on its first start it reads
# every shop; nothing else needs starting. It is restarted after the code and the cache are updated.
cp deploy/ripraptor-worker.service /etc/systemd/system/ripraptor-worker.service
# The reader's processor ceiling (CPUQuota in the unit: 50, half of one processor, unless .env says otherwise).
# RIPRAPTOR_WORKER_CPU_PERCENT is a whole number of percent of one processor, 10 to 400; anything else is left out.
WORKER_CPU="$(env_value RIPRAPTOR_WORKER_CPU_PERCENT)"
case "$WORKER_CPU" in
  ''|*[!0-9]*) ;;
  *) if [ "$WORKER_CPU" -ge 10 ] && [ "$WORKER_CPU" -le 400 ]; then
       sed -i "s/^CPUQuota=.*/CPUQuota=${WORKER_CPU}%/" /etc/systemd/system/ripraptor-worker.service
     fi ;;
esac
systemctl daemon-reload
systemctl enable -q ripraptor-worker
systemctl restart ripraptor-worker

echo
echo "Done. https://$DOMAIN should answer within a minute (Caddy fetches the certificate)."
echo "Create your admin login with:"
echo "  cd $DIR && sudo -u ripraptor bash -c 'set -a; . ./.env; set +a; .venv/bin/python manage.py createsuperuser'"
echo "Prices are being read now; watch with: journalctl -fu ripraptor-worker"
RIPRAPTOR_WORKER_THREADS="$(env_value RIPRAPTOR_WORKER_THREADS)"
echo "The background reader runs up to ${RIPRAPTOR_WORKER_THREADS:-6} jobs at once on this server's $(( $(awk '/^MemTotal:/ {print $2}' /proc/meminfo) / 1024 )) MB of memory."
echo "It may use up to $(sed -n 's/^CPUQuota=//p' /etc/systemd/system/ripraptor-worker.service) of one of this server's $(nproc) processors."
