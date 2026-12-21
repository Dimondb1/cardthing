"""
The cache every process shares.

The web workers, the cron commands and any command run by hand each run in
their own process. A cache kept in memory belongs to one process, so a
restock written by an import could not clear what the web workers had
cached. A folder of cache files is shared by all of them: a clear in one
process is seen by every other at once.

Every process that writes to it should run as the site's own user (the cron lines and the installer do): a file
another user writes is one the site cannot read. It is then treated as missing and rebuilt, not an error
(ripraptor/filecache.py).

Each update's entries are kept apart, in a folder of their own (release). New code must never read what old code
kept (a list pickled before a migration added a field), so until 21 Dec 2026 an update restarted the site, emptied
the folder and only then built every list and page again: for those minutes each visitor's page was built from
nothing, on two web workers, beside the update's own work. The owner's server log of that day: the site's own
address check waited 30 seconds, and pages took a second and more for twenty minutes ("it feels like it runs like
shit"). Now the update builds the next release's lists and pages in that release's own folder while the old version
still answers from its own, and the site switches to it already full (deploy/install.sh, the cache_release command).
"""

import logging
import os
import re
import shutil
import tempfile
from pathlib import Path

logger = logging.getLogger("ripraptor")

SERVER_CACHE_DIR = "/var/lib/ripraptor/cache"
# Django's file cache deletes a random third of its files whenever it holds more than MAX_ENTRIES (300 by
# default). The Claude judge keeps an entry per shop page it read, so 300 can be passed, and the cull can take
# the page lists, leaving a visitor to build them. Counting the files costs a folder listing either way.
FILE_CACHE_MAX_ENTRIES = 20000

MEMORY_CACHE = {
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    "LOCATION": "ripraptor",
}


def cache_dir(environ, debug, base_dir):
    """RIPRAPTOR_CACHE_DIR, else the server folder in production and .cache beside the code in development."""
    chosen = environ.get("RIPRAPTOR_CACHE_DIR", "").strip()
    if chosen:
        return Path(chosen)
    return base_dir / ".cache" if debug else Path(SERVER_CACHE_DIR)


RELEASE_FILE = "release"        # in the cache folder: the name of the release whose entries the site uses
RELEASES = "releases"           # and the folder in it that holds a folder of entries for each release
RELEASE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
ENTRY_SUFFIX = ".djcache"       # Django's name for a cache entry's file


def release(environ, directory):
    """The release whose entries this process reads and writes: RIPRAPTOR_CACHE_RELEASE when set (the update builds
    the next release's lists under it before the site switches), else the name in the cache folder's release file,
    else "" for the folder itself, as before releases were named. A name that is not a plain one counts as none."""
    chosen = environ.get("RIPRAPTOR_CACHE_RELEASE", "").strip()
    if not chosen:
        try:
            chosen = (Path(directory) / RELEASE_FILE).read_text().strip()
        except (OSError, UnicodeDecodeError):
            chosen = ""
    return chosen if RELEASE_NAME.fullmatch(chosen) else ""


def entries_dir(directory, name=""):
    """The folder a release's entries are kept in: its own under the cache folder, or the cache folder itself."""
    return Path(directory) / RELEASES / name if name else Path(directory)


def use_release(directory, name):
    """Name the release every process started from now uses. The file is swapped in whole, so a process starting
    meanwhile reads the old name or the new one, never half of either."""
    if not RELEASE_NAME.fullmatch(name or ""):
        raise ValueError(f"Not a release name: {name!r}")
    target = Path(directory) / RELEASE_FILE
    fresh = target.with_name(RELEASE_FILE + ".new")
    fresh.write_text(name + "\n")
    os.replace(fresh, target)


def prune_releases(directory, keep):
    """Delete what no process started from now reads: every other release's folder, and the entries kept in the cache
    folder itself before releases were named. Nothing is deleted without a release to keep. Only folders (never a
    link) directly in the releases folder, and entry files directly in the cache folder: the logs, locks and
    sitemaps beside them are not the cache's. Returns (folders deleted, old entries deleted)."""
    if not RELEASE_NAME.fullmatch(keep or ""):
        return 0, 0
    folders = entries = 0
    try:
        found = list(os.scandir(Path(directory) / RELEASES))
    except OSError:
        found = []
    for entry in found:
        if entry.name != keep and entry.is_dir(follow_symlinks=False):
            shutil.rmtree(entry.path, ignore_errors=True)
            folders += 1
    try:
        found = list(os.scandir(directory))
    except OSError:
        found = []
    for entry in found:
        if entry.name.endswith(ENTRY_SUFFIX) and entry.is_file(follow_symlinks=False):
            try:
                os.remove(entry.path)
                entries += 1
            except OSError:
                pass
    return folders, entries


def shared_caches(directory, release_name=""):
    """CACHES for a file cache in directory (in the release's own folder there, when one is named), or a per-process
    memory cache when the folder cannot be used."""
    directory = entries_dir(directory, release_name)
    try:
        os.makedirs(directory, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".write-check-"):
            pass
    except OSError as exc:
        logger.warning(
            "Cache folder %s cannot be used (%s). Each process keeps its own cache instead, "
            "so imports cannot clear what the site has cached.", directory, exc,
        )
        return {"default": dict(MEMORY_CACHE)}
    # Django's file cache, where an entry another user wrote is a miss and not an error (ripraptor/filecache.py).
    return {"default": {"BACKEND": "ripraptor.filecache.SharedFileCache", "LOCATION": str(directory),
                        "OPTIONS": {"MAX_ENTRIES": FILE_CACHE_MAX_ENTRIES}}}
