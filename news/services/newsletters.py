# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Sci-Bots' newsletters, read from its website once a month. Qt-free.

The newsletters page (NEWSLETTERS_URL) is fetched whenever there is no
cache yet, and from the month's NEWSLETTERS_FETCH_DAY on once that month
and then daily until the cache holds the month's newsletter; never twice in
a day, so a failed attempt waits for the next. Its newsletters, validated
as feed posts and known by their url, are kept in
``newsletters_cache.json`` in the application home and read back by
NewsletterCacheSource, one of the feed's sources. Any failure is logged and
keeps the old cache.

The fetch goes through Python's own TLS (urllib), never Qt's: Qt's OpenSSL
backend may load a second OpenSSL build next to Python's
(``thumbnails._use_native_tls_on_windows``), and this runs off the GUI
thread anyway.
"""

# Standard library imports.
import datetime
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from typing import NamedTuple
from urllib.request import Request, urlopen

# Enthought library imports.
from traits.api import File, HasTraits, provides
from traits.etsconfig.api import ETSConfig

# Microdrop utils imports.
from microdrop_utils.json_state_file import read_json_state, write_json_state

# Local imports.
from ..consts import (
    BUTTON_CLASS,
    IMAGE_LINK_CLASS,
    ITEM_CLASS,
    LAST_ATTEMPT_KEY,
    LAST_SUCCESS_KEY,
    MONTH_PATTERN,
    MONTH_PREFIXES,
    NEWSLETTER_KIND,
    NEWSLETTERS_CACHE_FILENAME,
    NEWSLETTERS_FETCH_DAY,
    NEWSLETTERS_FETCH_TIMEOUT_S,
    NEWSLETTERS_MAX_PAGE_BYTES,
    NEWSLETTERS_URL,
    NEWSLETTERS_USER_AGENT,
    POSTS_KEY,
)
from ..models.feed_schema import derive_post_id, is_web_url, parse_feed_payload
from .feed_sources import IFeedSource

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class NewsletterRefreshResult(NamedTuple):
    """What a refresh did: whether the cached newsletters changed, and the
    urls of those to count as already seen (a first fetch's backlog)."""

    changed: bool
    backlog_urls: list


def newsletters_cache_path():
    """The newsletters cache file. Resolved at call time, after the
    application has configured ``ETSConfig``."""
    return Path(ETSConfig.application_home) / NEWSLETTERS_CACHE_FILENAME


# ---------------------------------------------------------------------------
# Reading the page
# ---------------------------------------------------------------------------


class NewsletterPageParser(HTMLParser):
    """Collects each newsletter item's link, picture, title and month, as
    the page has them."""

    def __init__(self):
        super().__init__()

        #: One dict per item: ``href``, ``image``, ``title``, ``month``.
        self.items = []

        #: ``(field, closing tag)`` while inside the title or the month.
        self._capture = None

        #: Divs open inside the current item, its own included; 0 outside
        #: every item, where nothing is collected.
        self._open_divs = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()

        if not self._open_divs:
            if tag == "div" and ITEM_CLASS in classes:
                self.items.append({"href": "", "image": "", "title": "", "month": ""})
                self._open_divs = 1

            return

        if tag == "div":
            self._open_divs += 1

            return

        item = self.items[-1]

        if tag == "a" and (IMAGE_LINK_CLASS in classes or BUTTON_CLASS in classes):
            item["href"] = item["href"] or (attrs.get("href") or "").strip()

            if BUTTON_CLASS in classes:
                self._capture = ("month", "a")

        elif tag == "img" and not item["image"]:
            item["image"] = (attrs.get("src") or "").strip()

        elif tag == "p" and not item["title"]:
            self._capture = ("title", "p")

    def handle_endtag(self, tag):
        if self._capture is not None and tag == self._capture[1]:
            self._capture = None

        if tag == "div" and self._open_divs:
            self._open_divs -= 1

            # The item ends with its own div, whatever was left unclosed.
            if not self._open_divs:
                self._capture = None

    def handle_data(self, data):
        if self._capture is not None:
            self.items[-1][self._capture[0]] += data


def newsletter_month(text):
    """``text``'s month as a feed date, e.g. "2026-11" for "November 2026";
    "" when it names none."""
    match = MONTH_PATTERN.search(text)

    if match is None or match.group(1).lower() not in MONTH_PREFIXES:
        return ""

    month = MONTH_PREFIXES.index(match.group(1).lower()) + 1

    return f"{match.group(2)}-{month:02d}"


def _newsletter_post(item):
    """The feed post (a dict, not validated) a page item stands for."""
    image = item["image"]

    # Protocol-relative, as the store writes its pictures.
    if image.startswith("//"):
        image = f"https:{image}"

    # Known by its url alone, so a newsletter retitled on the site keeps
    # its id (and its seen state).
    return {
        "id": derive_post_id(item["href"], ""),
        "title": " ".join(item["title"].split()).removesuffix("."),
        "kind": NEWSLETTER_KIND,
        "date": newsletter_month(item["month"]),
        "url": item["href"],
        "image": image if image.startswith("https://") else "",
    }


def parse_newsletter_page(html):
    """The newsletters on the page as feed posts (dicts, not validated);
    items with no web link, such as "Coming soon!" placeholders, are left
    out."""
    parser = NewsletterPageParser()
    parser.feed(html)
    parser.close()

    return [_newsletter_post(item) for item in parser.items if is_web_url(item["href"])]


def valid_newsletters(posts):
    """The ``posts`` the feed's post model accepts; each problem with the
    others is logged."""
    valid = []

    for post in posts:
        parsed = parse_feed_payload(post)

        for error in parsed.errors:
            logger.warning(f"Newsletters page: {error}")

        if parsed.posts:
            valid.append(post)

    return valid


# ---------------------------------------------------------------------------
# When to fetch, and the cache
# ---------------------------------------------------------------------------


def newsletters_fetch_due(
    today, last_success=None, last_attempt=None, month_cached=False
):
    """Whether to fetch the page on ``today``: never twice in a day (a
    failed attempt waits for the next), always while nothing has ever been
    fetched, and otherwise from the month's NEWSLETTERS_FETCH_DAY on: once
    if the last success came before that day, and then daily until the
    cache holds a newsletter dated this month (``month_cached``)."""

    if last_attempt == today:
        return False

    if last_success is None:
        return True

    if today.day < NEWSLETTERS_FETCH_DAY:
        return False

    if last_success < today.replace(day=NEWSLETTERS_FETCH_DAY):
        return True

    return not month_cached


def _state_date(state, key):
    """The ISO date saved under ``key``; None when absent or unreadable."""
    try:
        return datetime.date.fromisoformat(state.get(key, ""))

    except (TypeError, ValueError):
        return None


def _has_month(posts, today):
    """Whether ``posts`` (the cached newsletters) hold one dated ``today``'s
    month."""
    month = f"{today.year}-{today.month:02d}"

    return any(isinstance(post, dict) and post.get("date") == month for post in posts)


def _backlog_urls(posts):
    """The urls of ``posts`` but the newest: what a first fetch counts as
    already seen, so the site's back issues do not pop up one by one."""
    newest = max(posts, key=lambda post: post["date"])

    return [post["url"] for post in posts if post is not newest]


def _save_cache(path, state):
    """Write the cache; False, with a warning, when it could not be."""
    saved = write_json_state(path, state)

    if not saved:
        logger.warning(f"Newsletters cache not saved to {path}; nothing changes")

    return saved


def fetch_newsletters_page(url=NEWSLETTERS_URL, timeout=NEWSLETTERS_FETCH_TIMEOUT_S):
    """The page's HTML, its first NEWSLETTERS_MAX_PAGE_BYTES at most.
    Raises OSError (URLError and timeouts included), HTTPException or
    ValueError."""
    request = Request(url, headers={"User-Agent": NEWSLETTERS_USER_AGENT})

    with urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"

        return response.read(NEWSLETTERS_MAX_PAGE_BYTES).decode(
            charset, errors="replace"
        )


def refresh_newsletters_if_due(path=None, today=None, fetch=fetch_newsletters_page):
    """Fetch the page with ``fetch()`` if due and keep its newsletters in
    the cache at ``path`` (the application home's by default). Returns a
    NewsletterRefreshResult; on the first fetch that fills the cache, its
    backlog is every newsletter but the newest. A failure, a page with no
    newsletter or a cache that cannot be saved is logged and changes
    nothing; never raises."""
    path = newsletters_cache_path() if path is None else Path(path)
    today = datetime.date.today() if today is None else today
    state = read_json_state(path) or {}
    cached = state.get(POSTS_KEY)
    cached = cached if isinstance(cached, list) else []
    unchanged = NewsletterRefreshResult(False, [])

    due = newsletters_fetch_due(
        today,
        _state_date(state, LAST_SUCCESS_KEY),
        _state_date(state, LAST_ATTEMPT_KEY),
        _has_month(cached, today),
    )

    if not due:
        return unchanged

    state[LAST_ATTEMPT_KEY] = today.isoformat()

    try:
        posts = valid_newsletters(parse_newsletter_page(fetch()))

    except (OSError, HTTPException, ValueError) as error:
        logger.warning(f"Newsletters not fetched from {NEWSLETTERS_URL}: {error}")
        _save_cache(path, state)

        return unchanged

    if not posts:
        logger.warning(f"No newsletters found on {NEWSLETTERS_URL}; cache kept")
        _save_cache(path, state)

        return unchanged

    changed = posts != cached
    backlog_urls = [] if cached else _backlog_urls(posts)
    state.update({POSTS_KEY: posts, LAST_SUCCESS_KEY: today.isoformat()})

    if not _save_cache(path, state):
        return unchanged

    logger.info(f"Fetched {len(posts)} newsletters from {NEWSLETTERS_URL}")

    return NewsletterRefreshResult(changed, backlog_urls)


@provides(IFeedSource)
class NewsletterCacheSource(HasTraits):
    """The newsletters last fetched from the website; none before the
    first fetch."""

    #: The cache file; the application home's unless set.
    path = File()

    def _path_default(self):
        return str(newsletters_cache_path())

    def load(self):
        posts = (read_json_state(self.path) or {}).get(POSTS_KEY, [])

        return posts if isinstance(posts, list) else []

    def resolve_image(self, image):
        return image
