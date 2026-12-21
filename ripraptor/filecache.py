"""
The shared file cache (ripraptor/caching.py), where a cache file this process may not read is a miss, not an error.

Django's file cache writes each entry as a file only its writer may read (tempfile.mkstemp: mode 600). The site runs
as its own user, so an entry written by any other user is one it cannot open, and Django's ``get`` lets that through
as a PermissionError: a 500 on every page that reads the entry, for as long as the file lies there. On 10 Nov 2026
the owner ran ``manage.py visibility_proof --inside`` on the server's console as root, as he had been told to. It
built the Pokémon and Magic pages and kept them, as root's files, and those two pages and llms.txt answered 500 until
the next update emptied the cache.

Here such a file is treated as not there. The site then builds the entry itself and writes its own copy over the
other user's, which it may do because the folder is its own: the next request mends it. The same goes for asking
whether an entry is there and for renewing one.

A write no longer lists the folder. Django's file cache lists every file in its folder before each write, to see
whether it holds MAX_ENTRIES yet (_cull), and deletes an entry that has run out only when someone reads it again. Most
of this site's entries are never read again (a search's token, an address's count for a minute, a page kept for a
list a crawler opened once), so the folder fills to its 20,000 and every write, one or more a page, pays for a listing
of them: measured at 1.1 ms a thousand files on a development machine, about 20 ms a write with the folder full. The
owner's server log of 21 Dec 2026 showed it: a Page not found, which asks the database nothing, took 116 ms on the
live server and 20 on a copy. Now each process looks at how full the folder is at most once a minute (LOOK_EVERY), and
the jobs delete what has run out every few minutes (sweep, from warm_pages), so the folder holds what is in use and
the cap is rarely near.
"""

import os
import pickle
import time

from django.core.cache.backends.base import DEFAULT_TIMEOUT
from django.core.cache.backends.filebased import FileBasedCache

LOOK_EVERY = 60          # seconds between one process's looks at how full the folder is
SWEEP_EVERY = 600        # seconds between sweeps of what has run out (sweep_if_due)
SWEPT = ".swept"         # a file in the folder whose time is the last sweep's, shared by every process
_looked = {}             # {folder: when this process may look again}, shared by its threads' cache objects


class SharedFileCache(FileBasedCache):
    def _cull(self):
        """Django's own cull (a random third deleted once the folder holds MAX_ENTRIES), at most once every LOOK_EVERY
        seconds in a process: its listing of the folder is what made every write slow."""
        now = time.monotonic()
        if now < _looked.get(self._dir, 0.0):
            return
        _looked[self._dir] = now + LOOK_EVERY
        super()._cull()

    def sweep(self, now=None):
        """Delete every entry that has run out, and the temporary files a killed process left. Returns (deleted,
        left). An entry another user wrote, or one being written, is left alone."""
        now = time.time() if now is None else now
        deleted = left = 0
        try:
            entries = list(os.scandir(self._dir))
        except FileNotFoundError:
            return 0, 0
        for entry in entries:
            try:
                if entry.name.endswith(self.cache_suffix):
                    with open(entry.path, "rb") as held:
                        try:
                            until = pickle.load(held)
                        except EOFError:
                            until = 0       # an empty file has run out, as Django reads it
                    if until is not None and until < now:
                        os.remove(entry.path)
                        deleted += 1
                    else:
                        left += 1
                elif entry.name.startswith("tmp") and entry.is_file() and entry.stat().st_mtime < now - 3600:
                    os.remove(entry.path)   # tempfile.mkstemp's name for a write that never finished
                    deleted += 1
            except (OSError, pickle.UnpicklingError):
                left += 1
        return deleted, left

    def sweep_if_due(self, now=None):
        """sweep(), unless any process swept in the last SWEEP_EVERY seconds. Returns (deleted, left) or None."""
        now = time.time() if now is None else now
        mark = os.path.join(self._dir, SWEPT)
        try:
            if os.stat(mark).st_mtime > now - SWEEP_EVERY:
                return None
        except OSError:
            pass
        try:
            self._createdir()
            with open(mark, "w"):
                pass
            os.utime(mark, (now, now))
        except OSError:
            return None
        return self.sweep(now)

    def get(self, key, default=None, version=None):
        try:
            return super().get(key, default, version)
        except PermissionError:
            return default

    def has_key(self, key, version=None):
        try:
            return super().has_key(key, version)
        except PermissionError:
            return False

    def touch(self, key, timeout=DEFAULT_TIMEOUT, version=None):
        try:
            return super().touch(key, timeout, version)
        except PermissionError:
            return False
