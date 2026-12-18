#!/usr/bin/env bash
# Is anything on the server that should not be there? A short, read-only report. It changes nothing and prints no
# keys or passwords. Run it as root on the server (the same console as the update command):
#
#   curl -fsSL https://raw.githubusercontent.com/Dimondb1/cardthing/claude/compassionate-edison-aot3li/deploy/integrity_check.sh | bash
#
# Written for Search Console's Twitch video pages under /en/ (18 Dec 2026), which were never this site's. It shows
# the code the site runs, files in the site's folder that GitHub does not have, uploads that are not pictures, anything
# that mentions Twitch, the web server's rules, what the site answers for those addresses, who can sign in to the
# server and to Admin, the timed jobs and what listens for connections. Sign-in addresses show their first half only.
( export TZ=Europe/London PAGER=cat GIT_PAGER=cat
D=/srv/ripraptor
h() { printf '== %s ==\n' "$*"; }
show() { o=$(cat); if [ -n "$o" ]; then printf '%s\n' "$o"; else echo '(nothing)'; fi; }
g() { if [ "$(stat -c %u "$D/.git" 2>/dev/null)" = 0 ]; then git -C "$D" "$@" 2>/dev/null; else runuser -u ripraptor -- git -C "$D" "$@"; fi; }
site() { runuser -u ripraptor -- bash -c 'cd "$0" && set -a && . ./.env && set +a && exec "$@"' "$D" "$@"; }
py() { site .venv/bin/python manage.py shell -c "$1" 2>&1 | grep -v -E '^[0-9:]+ (INFO|WARNING) |objects imported automatically|^$' | tail -n 40; }

h "1 The code the site runs (compare with GitHub's latest)"
g log -1 --date=format-local:'%a %d %b %H:%M' --format='%h %ad %s' | show
h "2 Files in the site's folder that differ from GitHub's, or that GitHub does not have"
g status --porcelain --untracked-files=all | head -n 30 | show
h "3 Uploads that are not pictures"
find "$D/media" -type f ! -iname '*.png' ! -iname '*.jpg' ! -iname '*.jpeg' ! -iname '*.webp' ! -iname '*.gif' \
  ! -iname '*.svg' ! -iname '*.ico' 2>/dev/null | head -n 20 | show
echo "uploads changed in the last 7 days: $(find "$D/media" -type f -mtime -7 2>/dev/null | wc -l)"
h "4 Files that mention Twitch and that GitHub does not have (the site's own code is in section 2)"
grep -rIl -i twitch "$D" /etc/caddy /var/www --exclude-dir=.venv --exclude-dir=.git --exclude-dir=staticfiles \
  --exclude-dir=media 2>/dev/null | while read -r f; do
  case "$f" in "$D"/*) g ls-files --error-unmatch "${f#"$D"/}" >/dev/null 2>&1 && continue ;; esac
  echo "$f"
done | head -n 20 | show
h "5 The web server's rules (Caddy)"
ls -l --time-style='+%d %b %Y %H:%M' /etc/caddy 2>/dev/null | tail -n +2 | show
grep -v -E '^\s*(#|$)' /etc/caddy/Caddyfile 2>/dev/null | show
h "6 What the site answers, read inside the server as Googlebot and Bingbot (the site's own check)"
py 'import re
from django.conf import settings
from web import proof
fetch = proof.inside(settings.RIPRAPTOR_SITE_URL)
for path in ("/en/how-to-download-twitch-vods/", "/en/download-twitch-vod/", "/en/twitch-vod-downloader/", "/en",
             "/sitemap-index.xml", "/sitemap_index.xml"):
    for crawler in ("Googlebot", "Bingbot"):
        status, body = fetch(path, crawler)
        title = re.search(r"<title>(.*?)</title", body, re.S)
        print(crawler, status, path, (title.group(1).strip()[:50] if title else ""), "MENTIONS TWITCH" if "twitch" in body.lower() else "")'
h "7 The database: wording, guides and products that mention Twitch"
py 'from content.models import SiteContent
from guides.models import Guide, Section
from catalogue.models import Product
print("wording", SiteContent.objects.filter(content__icontains="twitch").count(),
      "guides", Guide.objects.filter(title__icontains="twitch").count(),
      "guide sections", Section.objects.filter(body__icontains="twitch").count(),
      "products", Product.objects.filter(name__icontains="twitch").count())'
h "8 Admin accounts on the site"
py 'from django.contrib.auth import get_user_model
for u in get_user_model().objects.filter(is_staff=True).order_by("date_joined"):
    print(u.username, "superuser" if u.is_superuser else "staff", "active" if u.is_active else "switched off",
          "joined", u.date_joined.strftime("%d %b %Y"), "last in", u.last_login.strftime("%d %b %Y %H:%M") if u.last_login else "never")'
h "9 Who can sign in to the server"
awk -F: '$7 !~ /(nologin|false|sync|halt|shutdown)$/ {print $1}' /etc/passwd | tr '\n' ' '; echo
echo "admin group: $(getent group sudo | cut -d: -f4)"
for f in /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys; do
  [ -f "$f" ] && echo "$f: $(grep -c -v -E '^\s*(#|$)' "$f") key(s), changed $(date -r "$f" '+%d %b %Y')"
done | show
echo "last sign-ins:"
last -n 10 -w 2>/dev/null | grep -v -E '^(reboot|wtmp|$)' | awk '{print $1, $3, $4, $5, $6, $7}' \
  | sed -E 's/([0-9]+\.[0-9]+)\.[0-9]+\.[0-9]+/\1.x.x/' | show
h "10 Timed jobs (cron)"
for u in root ripraptor; do echo "-- $u: $(crontab -l -u "$u" 2>/dev/null | grep -c -v -E '^\s*(#|$)') line(s)"; done
crontab -l -u root 2>/dev/null | grep -v -E '^\s*(#|$)' | cut -c1-110
ls -l --time-style='+%d %b %Y' /etc/cron.d 2>/dev/null | tail -n +2 | awk '{print $6, $7, $8, $9}' | show
echo "the site's own lines that are not one of its jobs (expected: PYTHONUNBUFFERED=1 and RIPRAPTOR_NICE=10):"
crontab -l -u ripraptor 2>/dev/null | grep -v -E '^\s*(#|$)' | grep -v 'manage.py' | cut -c1-110 | show
h "11 Programs listening for connections"
ss -tlnp 2>/dev/null | tail -n +2 | awk '{print $4, $6}' | sed -E 's/users:\(\("([^"]+)".*/\1/' | sort -u | show
) 2>&1
