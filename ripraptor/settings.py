"""
Django settings for RipRaptor.

Values that differ between environments are read from environment variables.
The defaults are for local development only.
"""

import os
import sys
import tempfile
from pathlib import Path

from ripraptor.caching import MEMORY_CACHE, cache_dir, shared_caches
from ripraptor.caching import release as cache_release
from ripraptor.database import db_wait

BASE_DIR = Path(__file__).resolve().parent.parent


def preorder_alerts_from(value):
    """The aware moment pre-order alerts start, or None when the setting is empty."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    value = value.strip()
    if not value:
        return None
    moment = datetime.fromisoformat(value)   # raises ValueError on a typo
    return moment if moment.tzinfo else moment.replace(tzinfo=ZoneInfo("Europe/London"))


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


DEBUG = env_bool("DJANGO_DEBUG", default=True)

# .env.example's stand-in, public in the repository: a server left with it would sign every link and cookie with a
# key anyone can read, so it is refused like a short or repetitive key (Django's own deploy check, made a stop).
EXAMPLE_SECRET_KEYS = {"replace-with-a-long-random-string"}


def weak_secret_key(key):
    return key in EXAMPLE_SECRET_KEYS or len(key) < 50 or len(set(key)) < 5 or key.startswith("django-insecure-")


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError("Set DJANGO_SECRET_KEY when DJANGO_DEBUG is off.")
    SECRET_KEY = "dev-only-insecure-key-do-not-use-in-production"
elif not DEBUG and weak_secret_key(SECRET_KEY):
    raise RuntimeError("DJANGO_SECRET_KEY is the example one, or shorter than 50 characters: set a long random one.")

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]
if DEBUG:
    # Lets a phone on the same wifi open the site at http://<your computer's IP>:8000/
    ALLOWED_HOSTS.append("*")
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "content",
    "catalogue",
    "web",
    "inbox",
    "guides",
    "twostep",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # How long each page took, for Server health (catalogue/response_times.py): first after security, so it times the rest.
    "web.middleware.ResponseTimeMiddleware",
    # What the bots may take of the server (web/bot_limit.py): a bot over it is told to come back, before anything else.
    "web.bot_limit.BotLimitMiddleware",
    "ripraptor.csp.ContentSecurityPolicyMiddleware",
    # A page still opens when the database is too busy to renew the sign-in (ripraptor/sessions.py).
    "ripraptor.sessions.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "web.middleware.SmallFormMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "twostep.middleware.TwoStepMiddleware",
    # A first visit from abroad does a second of work in the browser before a page (web/botcheck.py).
    "web.botcheck.VisitorCheckMiddleware",
    "web.middleware.OwnerEditsMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "web.middleware.PageViewMiddleware",
    # A list page's own list alone for browse.js (web/browse_part.py): last, so it sees the view's page first.
    "web.browse_part.BrowsePartMiddleware",
]

# The admin sign-in lasts 12 hours from the last time it was used (the owner, 16 Dec 2026, after a test of the site
# found Admin still signed in on a shared browser: it had lasted two weeks). Used daily it is one sign-in a day; the
# admin home screen app asks again after a night. Only the admin has a session: public pages never start one, so
# this writes nothing for visitors.
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_AGE = 12 * 60 * 60
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

ROOT_URLCONF = "ripraptor.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # Searched before the apps, so templates/admin/base_site.html replaces Django's own (the admin app is first).
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "content.context_processors.site_content",
                "web.context_processors.site",
            ],
        },
    },
]

WSGI_APPLICATION = "ripraptor.wsgi.application"

# SQLite shared by gunicorn, the cron jobs and the background worker. WAL mode
# lets readers and writers run at once; the busy timeout (20 s, longer than any
# tidy transaction) makes a second writer wait instead of failing; IMMEDIATE
# transactions take the write lock at the start of atomic() so two writers
# cannot deadlock mid-transaction. A visitor's request waits at most one busy
# timeout for its counts (catalogue.pricing.drop_if_locked), well inside
# gunicorn's 60 s request timeout. An update's steps wait longer
# (RIPRAPTOR_DB_WAIT, set by deploy/install.sh; ripraptor/database.py).
DB_WAIT = db_wait(os.environ)
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("DJANGO_SQLITE_PATH", BASE_DIR / "db.sqlite3"),
        "OPTIONS": {
            "timeout": DB_WAIT,
            "transaction_mode": "IMMEDIATE",
            "init_command": f"PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout={DB_WAIT * 1000};",
        },
    }
}

# One cache shared by the web workers and every command, so a restock or a
# pre-order written by an import shows at once rather than when a worker's own
# copy expires. It is a folder of files (RIPRAPTOR_CACHE_DIR); a folder that
# cannot be created or written falls back to a per-process memory cache with a
# warning. The test run keeps a memory cache so it never reads or clears the
# development site's cache, and parallel test processes never share entries.
TESTING = sys.argv[1:2] == ["test"]
RIPRAPTOR_CACHE_DIR = cache_dir(os.environ, DEBUG, BASE_DIR)
# Each update's entries are kept in a folder of their own (ripraptor/caching.py release): RIPRAPTOR_CACHE_RELEASE, set
# by the update for the one step that builds the next release's pages, else the name the update last switched to.
RIPRAPTOR_CACHE_RELEASE = "" if TESTING else cache_release(os.environ, RIPRAPTOR_CACHE_DIR)
CACHES = ({"default": dict(MEMORY_CACHE)} if TESTING
          else shared_caches(RIPRAPTOR_CACHE_DIR, RIPRAPTOR_CACHE_RELEASE))
if TESTING:
    # Pause all (catalogue/crawl.py) is a file in this folder: the tests never see the development site's.
    RIPRAPTOR_CACHE_DIR = Path(tempfile.gettempdir()) / f"ripraptor-tests-{os.getpid()}"
# The pages a laptop helper sent back wait here until the reader saves them (catalogue/helper.py), then are deleted.
RIPRAPTOR_HELPER_DIR = Path(os.environ.get("RIPRAPTOR_HELPER_DIR", "").strip() or RIPRAPTOR_CACHE_DIR / "helper-reads")

# A clear of the list caches triggered by a save is skipped when this process
# cleared them less than this many seconds ago; the end of an import, a restock
# found by the stock watcher and the owner's fixes always clear. A shop read
# changes a few dozen listings, so this bounds the clears without leaving lists
# stale for the whole cache lifetime: a skipped clear makes the cached lists
# expire when the window closes. Tests clear on every save.
RIPRAPTOR_CACHE_CLEAR_SECONDS = 0 if TESTING else 30

# A cached list that background work changed (a shop read, a stock check, a tidy) is built again once its copy is
# this old, and no sooner. Building them all is several seconds of processor time, and until 28 Nov 2026 the reader did
# it after every job and every 30 seconds between: over four fifths of all the processor time it used. The owner, of
# a server with a second processor: "here we are cpu sitting at 99 percent again". The owner's own edits are never
# held to this (a hard clear builds at once), and visitors are served the copy there is meanwhile. The tests build
# at once, as they clear at once.
# Ten minutes from 1 Dec 2026, in place of two. On the live server the lists were 59% of the reader's processor
# time against 35% for reading shops, and prices were 6 to 11 hours old; the owner chose lists up to ten minutes
# behind so the shops are read ("Rebuild lists less, off to one side"). A list nothing cleared waits as long
# (web.listcache.refresh_age), and so do the whole pages kept (RIPRAPTOR_PAGE_CACHE_SECONDS below). The product
# page, the money page, is never cached and always shows the latest price.
RIPRAPTOR_LIST_REBUILD_SECONDS = 0 if TESTING else int(os.environ.get("RIPRAPTOR_LIST_REBUILD_SECONDS", "600"))
# How long after one of the owner's edits threw every kept page and list away before another edit may: a run of
# edits in Admin (merging duplicates one after another) threw them away each time, and visitors and search engines
# waited for each to be built again (web.listcache.mark_stale).
RIPRAPTOR_HARD_CLEAR_SECONDS = 0 if TESTING else int(os.environ.get("RIPRAPTOR_HARD_CLEAR_SECONDS", "300"))

# A clear waits for the transaction that changed the rows to commit: another
# worker could otherwise refill the lists from the rows as they were. Django's
# test cases never commit, so the tests clear at once unless a test turns this on.
RIPRAPTOR_CLEAR_AFTER_COMMIT = not TESTING

# A cleared list is served until a background job builds it again (web/listcache.py). The tests run no
# background jobs, so there a cleared list is built by the next request, as a missing one is, unless a
# test turns this on.
RIPRAPTOR_SERVE_STALE = not TESTING

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Europe/London"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
if not DEBUG:
    # WhiteNoise serves the collected static files with hashed names, so
    # browsers can cache them for a month. In development Django serves them.
    # The site's own stylesheets are collected without their comments
    # (ripraptor/staticstorage.py); the files in web/static keep them.
    MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")
    STORAGES["staticfiles"] = {"BACKEND": "ripraptor.staticstorage.LeanStaticFilesStorage"}
WHITENOISE_MAX_AGE = 60 * 60 * 24 * 30
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Import progress and errors go to the console (and so to the cron log on a server).
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(message)s", "datefmt": "%H:%M:%S"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "loggers": {
        "catalogue": {"handlers": ["console"], "level": "INFO", "propagate": False},
        # A page that fails (a 500) is written to the site's log with its traceback (journalctl -u ripraptor), as
        # Django only emails it otherwise. 17 Dec 2026: pages failed after an update and nothing said why.
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
    # Browsers that have seen the site once use https for it for a year, even if a link or a typed address says
    # http, so nobody between them and the site can serve a fake copy first.
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 365

# With the year above: every subdomain too, and the site may go on the browsers' built-in list (the owner submits it
# at hstspreload.org), so even a first visit is https. Nothing of the site's is served over plain http.
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

# RipRaptor settings ---------------------------------------------------------

# Admin and the dashboard take the password and a code from an authenticator app (twostep/). Off on a
# development machine (DJANGO_DEBUG on) unless set, and in tests, which turn it on where they need it.
RIPRAPTOR_TWO_STEP_REQUIRED = env_bool("RIPRAPTOR_TWO_STEP", default=not DEBUG) and not TESTING

# Brand name used in page titles and the wordmark.
RIPRAPTOR_SITE_NAME = "RipRaptor"

# Shown on the "How it works" page. Leave blank to hide the contact section.
RIPRAPTOR_CONTACT_EMAIL = os.environ.get("RIPRAPTOR_CONTACT_EMAIL", "")

# A listing that has not been checked for this many hours is treated as out of
# date. It still appears on the product page but is never used as the
# cheapest price.
RIPRAPTOR_STALE_AFTER_HOURS = int(os.environ.get("RIPRAPTOR_STALE_AFTER_HOURS", "72"))
# An eBay price not confirmed for this long is not shown as buyable until it is checked again (catalogue/models.py
# ebay_stale_cutoff): eBay items sell out in hours.
RIPRAPTOR_EBAY_STALE_AFTER_HOURS = int(os.environ.get("RIPRAPTOR_EBAY_STALE_AFTER_HOURS", "24"))

# Window used for "Price drops this week" and "Popular this week".
RIPRAPTOR_TRENDING_DAYS = 7

# Length of the price history chart on product pages.
RIPRAPTOR_HISTORY_DAYS = 90

RIPRAPTOR_PAGE_SIZE = 24

# Trending and biggest savings are worked out from every priced product, so
# the result is kept for this many seconds.
RIPRAPTOR_HOME_CACHE_SECONDS = int(os.environ.get("RIPRAPTOR_HOME_CACHE_SECONDS", "300"))

# A cached list (web/listcache.py) is served while the background jobs build it again, stale or not, but
# never once its build started longer ago than this: the visitor who finds it that old builds it first.
# Twice RIPRAPTOR_LIST_REBUILD_SECONDS, so the jobs have that long again to build a list before a visitor must:
# at the same figure every visitor would find the list too old just as the jobs came to it. It is the ceiling
# for when no job is running, not the usual age.
RIPRAPTOR_LIST_MAX_STALE_SECONDS = int(os.environ.get("RIPRAPTOR_LIST_MAX_STALE_SECONDS", "1200"))
# How long a built game or set page is served whole from the shared cache (web.pagecache). 0 turns it off,
# as the tests do: a test reads a page, changes something and reads it again, and its own tests turn it on.
# Ten minutes, as the lists (RIPRAPTOR_LIST_REBUILD_SECONDS): each game's page is built again by the reader
# once its copy has gone, and at five minutes that was every game's whole page twelve times an hour.
RIPRAPTOR_PAGE_CACHE_SECONDS = 0 if TESTING else int(os.environ.get("RIPRAPTOR_PAGE_CACHE_SECONDS", "600"))
# How long the jobs may keep a game's page of one kind of product on without building it again while nothing it shows
# has changed (web/page_changes.py). A changed price is never held to this. 0 builds every page every time.
RIPRAPTOR_PAGE_UNCHANGED_SECONDS = int(os.environ.get("RIPRAPTOR_PAGE_UNCHANGED_SECONDS", "1800"))
# A kept page past its time is still given to the visitor at once and built again behind them (web/pagecache.py),
# so nobody waits for a build. RIPRAPTOR_PAGE_REFRESH_BEHIND=0 puts back a build in the visit that finds it run out.
RIPRAPTOR_PAGE_REFRESH_BEHIND = env_bool("RIPRAPTOR_PAGE_REFRESH_BEHIND", default=True) and not TESTING
# How long a visitor's own browser may reuse a page kept above without asking the server again (Cache-Control:
# private, max-age). Only pages that are the same for everyone say it; a product's page and a search never do.
# 0 says nothing, as before.
RIPRAPTOR_BROWSER_CACHE_SECONDS = int(os.environ.get("RIPRAPTOR_BROWSER_CACHE_SECONDS", "60"))

# A product counts as "back in stock" for this long after a shop restocks it.

# Jobs the background reader (manage.py run_worker) runs at once. 2 suits a server with under 1 GB of memory.
RIPRAPTOR_WORKER_THREADS = int(os.environ.get("RIPRAPTOR_WORKER_THREADS", "6"))

# Google AdSense publisher id (ca-pub-...). Empty means no adverts and no
# Google script on any page. Set it once AdSense has approved the site.
RIPRAPTOR_ADSENSE_CLIENT = os.environ.get("RIPRAPTOR_ADSENSE_CLIENT", "").strip()

# Free DB-IP country database for visitor countries on the Insights page.
# Empty, or no file there, means countries are not recorded. fetch_geoip downloads it.
RIPRAPTOR_GEOIP_DB = os.environ.get("RIPRAPTOR_GEOIP_DB", "").strip()

# Awin publisher id. Loads Awin's MasterTag on every public page so clicks
# through Awin shops are tracked. Empty means no Awin script.
RIPRAPTOR_AWIN_PUBLISHER_ID = os.environ.get("RIPRAPTOR_AWIN_PUBLISHER_ID", "3111686").strip()

# Search engines' proof that the site is the owner's, as the meta tag each one gives: the content of Google Search
# Console's "HTML tag" and Bing Webmaster Tools' one. Empty means no tag. Bing can also import the site from Search
# Console, which needs no tag of its own.
RIPRAPTOR_GOOGLE_VERIFICATION = os.environ.get("RIPRAPTOR_GOOGLE_VERIFICATION", "").strip()
RIPRAPTOR_BING_VERIFICATION = os.environ.get("RIPRAPTOR_BING_VERIFICATION", "").strip()

# Each hour, the product pages that changed are sent to IndexNow (Bing and the engines that share it), so they are
# found within the hour (catalogue/indexnow.py). Off on a development machine unless set, and in tests.
RIPRAPTOR_INDEXNOW = env_bool("RIPRAPTOR_INDEXNOW", default=not DEBUG) and not TESTING

# Google Analytics 4 measurement id (G-...). Google's tag loads only after a visitor allows analytics on the
# card, and never on pages whose address is a private link. Empty means no card and no Google script. Off
# on a development machine (DJANGO_DEBUG on) unless set, so testing never counts as a visit. The owner's
# property's web stream (Admin, Data streams); until 30 Oct 2026 the site sent to an id no stream of theirs had,
# so their reports stayed empty.
RIPRAPTOR_GA_ID = os.environ.get("RIPRAPTOR_GA_ID", "" if DEBUG else "G-TZW5ZVM9H8").strip()

# Amazon Associates: the Creators API credential (its ID and secret, from Associates Central, Tools, Creators API) and
# the tracking tag (ripraptor-21). Set here, or saved from Admin, Amazon into RIPRAPTOR_AMAZON_KEY_FILE (set below);
# these win. Without a credential Amazon is not read, and the tag alone tags the Amazon search links.
RIPRAPTOR_AMAZON_CREDENTIAL_ID = os.environ.get("RIPRAPTOR_AMAZON_CREDENTIAL_ID", "").strip()
RIPRAPTOR_AMAZON_CREDENTIAL_SECRET = os.environ.get("RIPRAPTOR_AMAZON_CREDENTIAL_SECRET", "").strip()
RIPRAPTOR_AMAZON_PARTNER_TAG = os.environ.get("RIPRAPTOR_AMAZON_PARTNER_TAG", "").strip()
# New products looked up on Amazon a day, shared over the day's runs. Amazon allows 8,640 calls a day at first.
RIPRAPTOR_AMAZON_DAILY_LIMIT = int(os.environ.get("RIPRAPTOR_AMAZON_DAILY_LIMIT", "2000"))
# How long an Amazon price is shown on its product page after it was checked (web.views.amazon_offer).
RIPRAPTOR_AMAZON_SHOW_HOURS = int(os.environ.get("RIPRAPTOR_AMAZON_SHOW_HOURS", "24"))
# The Android app on Google Play (web/android_app.py, android/twa-manifest.json): its package name, which can never
# change once the app is published. The site's /.well-known/assetlinks.json names it with the fingerprints saved in
# Admin, Android app.
RIPRAPTOR_ANDROID_PACKAGE = os.environ.get("RIPRAPTOR_ANDROID_PACKAGE", "com.ripraptor.app")

# eBay Partner Network: a developer keyset (App ID and Cert ID from
# developer.ebay.com, production) and the EPN campaign id. All three set
# means eBay is read once a day.
# Back-in-stock emails, sent through Zoho ZeptoMail. All of token and from address set turns them on.
RIPRAPTOR_ZEPTOMAIL_TOKEN = os.environ.get("RIPRAPTOR_ZEPTOMAIL_TOKEN", "").strip()
# Zoho renamed ZeptoMail to Zoho CPaaS; this is the address its Mail Agent API page gives.
RIPRAPTOR_ZEPTOMAIL_URL = os.environ.get("RIPRAPTOR_ZEPTOMAIL_URL", "https://cpaas.zoho.com/v1.1/email").strip()
RIPRAPTOR_MAIL_FROM = os.environ.get("RIPRAPTOR_MAIL_FROM", "alerts@ripraptor.com").strip()
RIPRAPTOR_SITE_URL = os.environ.get("RIPRAPTOR_SITE_URL", "https://ripraptor.com").strip().rstrip("/")
# Alerts asked for on or after this moment are also emailed when a shop opens pre-orders. deploy/install.sh
# writes the moment it first installs this code, so people who asked before then, when the form promised
# only back in stock, hear only that. Empty means no pre-order emails at all. An ISO date or date and time;
# without a zone it is UK time. A value that does not parse stops the site starting rather than guess.
RIPRAPTOR_PREORDER_ALERTS_FROM = preorder_alerts_from(os.environ.get("RIPRAPTOR_PREORDER_ALERTS_FROM", ""))
RIPRAPTOR_INBOX_NOTIFY_EMAIL = os.environ.get("RIPRAPTOR_INBOX_NOTIFY_EMAIL", "").strip()
RIPRAPTOR_NTFY_TOPIC = os.environ.get("RIPRAPTOR_NTFY_TOPIC", "").strip()
RIPRAPTOR_NTFY_URL = os.environ.get("RIPRAPTOR_NTFY_URL", "https://ntfy.sh").strip()
# The owner is also told when the background reader stops, a shop keeps failing for a day or doubtful
# prices pile up, at most once a day each. Off sends nothing about crawling; new messages are still sent.
RIPRAPTOR_CRAWL_PUSHES = env_bool("RIPRAPTOR_CRAWL_PUSHES", default=True)
# Posts to the owner's Discord server (catalogue/discord.py) go to the channels set up in admin. Until the first
# is, this one channel's webhook address gets every update.
RIPRAPTOR_DISCORD_WEBHOOK = os.environ.get("RIPRAPTOR_DISCORD_WEBHOOK", "").strip()
if TESTING:
    # A test run started from a shell holding the server's .env must never reach the owner's phone, inbox or
    # Discord.
    # Tests that send set these with override_settings and catch what would go out.
    RIPRAPTOR_NTFY_TOPIC = RIPRAPTOR_INBOX_NOTIFY_EMAIL = RIPRAPTOR_ZEPTOMAIL_TOKEN = ""
    RIPRAPTOR_DISCORD_WEBHOOK = ""
    # The server's cut-off would change which form and emails the alert tests see; they set their own.
    RIPRAPTOR_PREORDER_ALERTS_FROM = None

RIPRAPTOR_EBAY_APP_ID = os.environ.get("RIPRAPTOR_EBAY_APP_ID", "").strip()
RIPRAPTOR_EBAY_CERT_ID = os.environ.get("RIPRAPTOR_EBAY_CERT_ID", "").strip()
RIPRAPTOR_EBAY_CAMPAIGN_ID = os.environ.get("RIPRAPTOR_EBAY_CAMPAIGN_ID", "").strip()
# Products checked on eBay per daily run. The Browse API allows 5,000 calls a day.
RIPRAPTOR_EBAY_DAILY_LIMIT = int(os.environ.get("RIPRAPTOR_EBAY_DAILY_LIMIT", "4800"))

# Price imports may record a retailer's product image for products that have
# no uploaded image. Turn off if you would rather upload every image yourself.
RIPRAPTOR_USE_FEED_IMAGES = env_bool("RIPRAPTOR_USE_FEED_IMAGES", default=True)
# The hourly picture check (catalogue/pictures.py) asks shops whether their pictures are still there. Off in the
# tests, which never reach the internet; a test turns it on with a fake answer.
RIPRAPTOR_CHECK_PICTURES = env_bool("RIPRAPTOR_CHECK_PICTURES", default=not TESTING)

# Price imports may add sealed products they find in shops to the catalogue.
RIPRAPTOR_AUTO_CATALOGUE = env_bool("RIPRAPTOR_AUTO_CATALOGUE", default=True)

# The background reader looks for other shops selling products that one shop sells, or none, at the
# shops already added (catalogue/finder.py). The tests turn it on where they need it, so the reader's
# own tests see only the jobs they set up.
RIPRAPTOR_FINDER = env_bool("RIPRAPTOR_FINDER", default=True) and not TESTING

# The background reader reads free publisher and community sources for announced sets and release dates
# (catalogue/releases.py). Off in tests, which turn it on where they need it.
RIPRAPTOR_RELEASES = env_bool("RIPRAPTOR_RELEASES", default=True) and not TESTING

# The autopilot answers the Things to check rows the evidence settles, every hour in tidy_all
# (catalogue/autopilot.py). Off in tests, which turn it on where they need it.
RIPRAPTOR_AUTOPILOT = env_bool("RIPRAPTOR_AUTOPILOT", default=True) and not TESTING

# The Claude judge (catalogue/judge.py) answers the Things to check rows the autopilot leaves, from cron
# (judge_checks), once the owner saves a key and switches it on. It is a paid service: the owner sets the
# monthly limit on the page, and it can never be set above RIPRAPTOR_CLAUDE_MAX_MONTHLY_USD. The key is
# saved from the page into a file only the site can read (RIPRAPTOR_CLAUDE_KEY_FILE, by default beside the
# database), or given as RIPRAPTOR_CLAUDE_API_KEY, which wins. Off in tests.
RIPRAPTOR_CLAUDE = env_bool("RIPRAPTOR_CLAUDE", default=True) and not TESTING
# What the bots may take of the website (web/bot_limit.py; the limits are in Crawler settings). Off in tests, which
# switch it on where they check it.
RIPRAPTOR_BOT_LIMIT = env_bool("RIPRAPTOR_BOT_LIMIT", default=True) and not TESTING
RIPRAPTOR_CLAUDE_API_KEY = os.environ.get("RIPRAPTOR_CLAUDE_API_KEY", "").strip()
RIPRAPTOR_CLAUDE_KEY_FILE = os.environ.get("RIPRAPTOR_CLAUDE_KEY_FILE", "").strip() or str(
    Path(DATABASES["default"]["NAME"]).with_name("claude-key")
)
# The owner's own mailbox password (an app password from Zoho) for sending shop outreach emails from the app
# (inbox/sending.py), saved from the Sending page in Admin into a file only the site can read, beside the database.
RIPRAPTOR_OUTREACH_PASSWORD_FILE = os.environ.get("RIPRAPTOR_OUTREACH_PASSWORD_FILE", "").strip() or str(
    Path(DATABASES["default"]["NAME"]).with_name("outreach-mail-password")
)
# A ZeptoMail token for shop emails alone (a Mail Agent of their own), saved from the same page into a file beside
# the database. Without one, shop emails use RIPRAPTOR_ZEPTOMAIL_TOKEN, as the alert emails do.
RIPRAPTOR_OUTREACH_TOKEN_FILE = os.environ.get("RIPRAPTOR_OUTREACH_TOKEN_FILE", "").strip() or str(
    Path(DATABASES["default"]["NAME"]).with_name("outreach-zeptomail-token")
)
# The Amazon Creators API credential and tag saved from Admin, Amazon (catalogue/amazon.py), beside the database.
RIPRAPTOR_AMAZON_KEY_FILE = os.environ.get("RIPRAPTOR_AMAZON_KEY_FILE", "").strip() or str(
    Path(DATABASES["default"]["NAME"]).with_name("amazon-keys")
)
# The owner's Zoho Mail connection for sending every site email through their mailbox's web API instead of ZeptoMail
# (catalogue/zoho_mail.py), saved from Admin, Email sending, beside the database. Empty in tests, which set their own,
# so a test run never sends through the owner's mailbox.
RIPRAPTOR_ZOHO_MAIL_FILE = os.environ.get("RIPRAPTOR_ZOHO_MAIL_FILE", "").strip() or ("" if TESTING else str(
    Path(DATABASES["default"]["NAME"]).with_name("zoho-mail")
))
RIPRAPTOR_CLAUDE_MAX_MONTHLY_USD = int(os.environ.get("RIPRAPTOR_CLAUDE_MAX_MONTHLY_USD", "100") or 100)
# Before Claude is asked about a row, the shop pages involved are read for evidence (catalogue/shop_pages.py),
# politely and at most 60 a run. Off in tests, which give it recorded pages.
RIPRAPTOR_CLAUDE_PAGES = env_bool("RIPRAPTOR_CLAUDE_PAGES", default=True) and not TESTING
