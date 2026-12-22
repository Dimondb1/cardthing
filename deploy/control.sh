#!/usr/bin/env bash
# Runs the two things the site may ask root for: an update, and a restart. install.sh copies this to
# /usr/local/sbin/ripraptor-control, and systemd (ripraptor-control@.path) runs it when the owner taps a button on
# Admin's Update the site page (web/site_update.py). The owner, 22 Dec 2026: "the console is such a faff".
#
# The site runs as ripraptor, which can change nothing root runs. All it can do is make an empty file called "update"
# or "restart" in $ASKED, a folder of root's in /run. Only that the file is there counts: nothing in it is ever read,
# so a break-in to the site could start an update to the code on GitHub or a restart, and nothing else. What to update
# to comes from $CONF, which install.sh wrote and only root can change. The logs are root's too: ripraptor reads them.
#
#   ripraptor-control update|restart     what the button asked for
#   ripraptor-control ended              after either, however it ended: says so in the log when nothing else did
set -uo pipefail
ASKED="${RIPRAPTOR_CONTROL_ASKED:-/run/ripraptor-control}"
LOGS="${RIPRAPTOR_CONTROL_LOGS:-/var/log/ripraptor-update}"
CONF="${RIPRAPTOR_CONTROL_CONF:-/etc/ripraptor-update.conf}"
LOCK="${RIPRAPTOR_CONTROL_LOCK:-/run/ripraptor-update.lock}"
SOURCE="${RIPRAPTOR_CONTROL_SOURCE:-https://raw.githubusercontent.com/Dimondb1/cardthing}"
umask 022
export TZ=UTC

# Each line with its time (UTC), so the page can say how long each step has taken.
stamped() { while IFS= read -r line || [ -n "$line" ]; do printf '%(%Y-%m-%dT%H:%M:%SZ)T %s\n' -1 "$line"; done; }
say() { printf '%s\n' "$1" | stamped >> "$2"; }
new_log() {
  [ ! -f "$LOGS/$1.log" ] || mv -f "$LOGS/$1.log" "$LOGS/$1-before.log"
  : > "$LOGS/$1.log"
}
updating() { ! flock -n "$LOCK" true; }   # install.sh holds the lock while it runs, from here or from the console

case "${1:-}" in
  update)
    rm -f "$ASKED/update"
    new_log update
    log="$LOGS/update.log"
    say "== Started from Admin" "$log"
    if updating; then say "An update is already running from the console." "$log"; say "== Failed (1)" "$log"; exit 1; fi
    script="$(mktemp)"
    trap 'rm -f "$script"' EXIT
    mapfile -t conf < "$CONF"
    branch="${conf[0]:-}"
    if [ "${#conf[@]}" -lt 2 ] || [ -z "$branch" ]; then
      say "The update's settings ($CONF) are missing. Run the update once from the console." "$log"; code=1
    elif ! curl -fsSL --retry 3 --max-time 120 "$SOURCE/$branch/deploy/install.sh" -o "$script" 2>> "$log"; then
      say "The update could not be downloaded from GitHub. Nothing was changed." "$log"; code=1
    else
      BRANCH="$branch" bash "$script" "${conf[@]:1}" 2>&1 < /dev/null | stamped >> "$log"
      code="${PIPESTATUS[0]}"
    fi
    if [ "$code" = 0 ]; then say "== Finished" "$log"; else say "== Failed ($code)" "$log"; fi
    exit "$code" ;;
  restart)
    rm -f "$ASKED/restart"
    new_log restart
    log="$LOGS/restart.log"
    say "== Started from Admin" "$log"
    if updating; then say "An update is running, so nothing was restarted." "$log"; say "== Failed (1)" "$log"; exit 1; fi
    code=0
    systemctl restart ripraptor 2>&1 | stamped >> "$log" || code=1
    systemctl restart ripraptor-worker 2>&1 | stamped >> "$log" || code=1
    if [ "$code" = 0 ]; then say "== Finished" "$log"; else say "== Failed ($code)" "$log"; fi
    exit "$code" ;;
  ended)
    for name in update restart; do
      log="$LOGS/$name.log"
      if [ "${2:-$name}" = "$name" ] && [ -s "$log" ] && ! grep -qE '^[^ ]+ == (Finished|Failed|Stopped)' "$log"; then
        say "== Stopped before it finished" "$log"
      fi
    done ;;
  *) echo "Usage: ripraptor-control update|restart" >&2; exit 2 ;;
esac
