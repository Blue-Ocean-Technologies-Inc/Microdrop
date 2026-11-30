# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Newsletters from Sci-Bots' website: the page parsed into feed posts, the
monthly fetch rule with its once-a-day throttle, the first fetch's backlog,
the cache kept on failure, and the fetched newsletters merged with the feed
file's by url, under the feed file's id."""

# Standard library imports.
import datetime
import json

# Third-party imports.
import pytest

# Microdrop package imports.
from news.consts import LAST_ATTEMPT_KEY, LAST_SUCCESS_KEY, POSTS_KEY
from news.controllers.feed_controller import read_feed_sources
from news.models.feed_schema import derive_post_id
from news.services.feed_sources import JsonFileFeedSource
from news.services.newsletters import (
    NewsletterCacheSource,
    NewsletterRefreshResult,
    newsletter_month,
    newsletters_fetch_due,
    parse_newsletter_page,
    refresh_newsletters_if_due,
    valid_newsletters,
)

NOVEMBER_URL = (
    "https://mailchi.mp/37aa3ccc5ed0/our-new-product-is-available-now-6761013"
)
SEPTEMBER_URL = (
    "https://mailchi.mp/ca50665d1c53/our-new-product-is-available-now-6758621"
)

PAGE = f"""
<div class="multi-column__item grid__item">
  <a href="{NOVEMBER_URL}" class="multi-column__image-wrapper">
    <img src="//sci-bots.com/cdn/shop/files/12_news.png?v=1&amp;width=800" alt="">
  </a>
  <div class="multi-column__text-container">
    <p>DMF support multiplexed microRNA profiling for <b>pediatric</b> sepsis.</p>
    <div class="button-wrapper">
      <a href="{NOVEMBER_URL}" class="multi-column__button button">November 2026</a>
    </div>
  </div>
</div>
<div class="multi-column__item grid__item">
  <a href="" class="multi-column__image-wrapper">
    <img src="//sci-bots.com/cdn/shop/files/soon.png?width=800" alt="">
  </a>
  <div class="multi-column__text-container">
    <p>Coming soon!</p>
    <div class="button-wrapper">
      <a href="" class="multi-column__button button">December 2026</a>
    </div>
  </div>
</div>
"""

NOVEMBER_POST = {
    "id": derive_post_id(NOVEMBER_URL, ""),
    "title": "DMF support multiplexed microRNA profiling for pediatric sepsis",
    "kind": "newsletter",
    "date": "2026-11",
    "url": NOVEMBER_URL,
    "image": "https://sci-bots.com/cdn/shop/files/12_news.png?v=1&width=800",
}

SEPTEMBER_ITEM = f"""
<div class="multi-column__item grid__item">
  <a href="{SEPTEMBER_URL}" class="multi-column__image-wrapper"></a>
  <div class="multi-column__text-container">
    <p>MicroTAS 2026 and DMF for Multiplexed Sepsis Biomarkers</p>
    <a href="{SEPTEMBER_URL}" class="multi-column__button button">September 2026</a>
  </div>
</div>
"""

UNCHANGED = NewsletterRefreshResult(False, [])


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------


def test_the_page_gives_its_linked_newsletters_and_skips_placeholders():
    assert parse_newsletter_page(PAGE) == [NOVEMBER_POST]


def test_nothing_outside_an_item_leaks_into_it():
    # An item with neither title nor picture, then a footer after it.
    page = f"""
    <div class="multi-column__item">
      <div class="button-wrapper">
        <a href="{NOVEMBER_URL}" class="multi-column__button">November 2026</a>
      </div>
    </div>
    <p>Sign up for our newsletter</p>
    <img src="https://sci-bots.com/footer.png">
    """

    [post] = parse_newsletter_page(page)

    assert (post["title"], post["image"], post["date"]) == ("", "", "2026-11")


@pytest.mark.parametrize(
    "text, date",
    [
        ("November 2026", "2026-11"),
        ("SEPTEMBER 2026", "2026-09"),
        (" Sept 2026 ", "2026-09"),
        ("Coming soon!", ""),
        ("Smarch 2026", ""),
    ],
)
def test_a_button_month_reads_as_a_feed_date(text, date):
    assert newsletter_month(text) == date


def test_posts_the_feed_model_rejects_are_dropped():
    undated = {**NOVEMBER_POST, "date": ""}

    assert valid_newsletters([NOVEMBER_POST, undated]) == [NOVEMBER_POST]


# ---------------------------------------------------------------------------
# When to fetch
# ---------------------------------------------------------------------------

OCTOBER_10 = datetime.date(2026, 10, 10)
NOVEMBER_8 = datetime.date(2026, 11, 8)
NOVEMBER_20 = datetime.date(2026, 11, 20)


@pytest.mark.parametrize(
    "today, last_success, last_attempt, month_cached, due",
    [
        # Nothing fetched yet: any day.
        (datetime.date(2026, 11, 3), None, None, False, True),
        # Before the 8th: last month's fetch still stands.
        (datetime.date(2026, 11, 7), OCTOBER_10, None, False, False),
        # From the 8th, once.
        (NOVEMBER_8, OCTOBER_10, None, False, True),
        (NOVEMBER_20, OCTOBER_10, None, False, True),
        # Fetched early in the month (no cache then): again from the 8th.
        (NOVEMBER_8, datetime.date(2026, 11, 2), None, True, True),
        # This month's newsletter cached: nothing until next month's 8th.
        (NOVEMBER_20, NOVEMBER_8, None, True, False),
        (datetime.date(2026, 12, 7), NOVEMBER_20, None, False, False),
        # Published late: daily until it is cached, never twice a day.
        (NOVEMBER_20, NOVEMBER_8, None, False, True),
        (NOVEMBER_20, NOVEMBER_8, NOVEMBER_20, False, False),
        # A failed attempt waits for the next day.
        (
            datetime.date(2026, 11, 9),
            OCTOBER_10,
            datetime.date(2026, 11, 9),
            False,
            False,
        ),
        (
            datetime.date(2026, 11, 10),
            OCTOBER_10,
            datetime.date(2026, 11, 9),
            False,
            True,
        ),
        (datetime.date(2026, 11, 3), None, datetime.date(2026, 11, 3), False, False),
    ],
)
def test_the_page_is_fetched_from_the_8th_until_the_months_newsletter(
    today, last_success, last_attempt, month_cached, due
):
    assert newsletters_fetch_due(today, last_success, last_attempt, month_cached) == due


@pytest.mark.parametrize(
    "cached_month, fetched", [("2026-11", False), ("2026-10", True)]
)
def test_the_cache_says_whether_the_months_newsletter_is_in(
    tmp_path, cached_month, fetched
):
    path = tmp_path / "newsletters_cache.json"
    cached = {**NOVEMBER_POST, "date": cached_month}
    old = {POSTS_KEY: [cached], LAST_SUCCESS_KEY: NOVEMBER_8.isoformat()}
    path.write_text(json.dumps(old), encoding="utf-8")
    fetches = []

    def fetch():
        fetches.append(1)

        return PAGE

    refresh_newsletters_if_due(path, NOVEMBER_20, fetch=fetch)

    assert bool(fetches) == fetched


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_a_fetch_fills_the_cache(tmp_path):
    path = tmp_path / "newsletters_cache.json"

    result = refresh_newsletters_if_due(path, OCTOBER_10, fetch=lambda: PAGE)

    assert result == NewsletterRefreshResult(True, [])
    assert _read(path) == {
        POSTS_KEY: [NOVEMBER_POST],
        LAST_ATTEMPT_KEY: "2026-10-10",
        LAST_SUCCESS_KEY: "2026-10-10",
    }


def test_only_the_first_fetch_has_a_backlog_of_all_but_the_newest(tmp_path):
    path = tmp_path / "newsletters_cache.json"
    page = SEPTEMBER_ITEM + PAGE

    first = refresh_newsletters_if_due(path, OCTOBER_10, fetch=lambda: page)
    later = refresh_newsletters_if_due(path, NOVEMBER_8, fetch=lambda: page)

    assert first == NewsletterRefreshResult(True, [SEPTEMBER_URL])
    assert later == UNCHANGED


def test_a_cache_that_cannot_be_saved_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "news.services.newsletters.write_json_state", lambda path, data: False
    )

    result = refresh_newsletters_if_due(
        tmp_path / "newsletters_cache.json", OCTOBER_10, fetch=lambda: PAGE
    )

    assert result == UNCHANGED


@pytest.mark.parametrize("page", [OSError("offline"), "<html>no newsletters</html>"])
def test_a_failed_fetch_keeps_the_cache_and_waits_a_day(tmp_path, page):
    path = tmp_path / "newsletters_cache.json"
    old = {POSTS_KEY: [NOVEMBER_POST], LAST_SUCCESS_KEY: "2026-10-10"}
    path.write_text(json.dumps(old), encoding="utf-8")
    fetches = []

    def fetch():
        fetches.append(page)

        if isinstance(page, Exception):
            raise page

        return page

    today = datetime.date(2026, 11, 9)

    assert refresh_newsletters_if_due(path, today, fetch=fetch) == UNCHANGED
    assert _read(path) == {**old, LAST_ATTEMPT_KEY: "2026-11-09"}

    # Not tried again the same day.
    assert refresh_newsletters_if_due(path, today, fetch=fetch) == UNCHANGED
    assert len(fetches) == 1


# ---------------------------------------------------------------------------
# Merged with the feed file
# ---------------------------------------------------------------------------


def test_fetched_newsletters_win_over_the_feed_files_by_url(tmp_path):
    cache = tmp_path / "newsletters_cache.json"
    cache.write_text(json.dumps({POSTS_KEY: [NOVEMBER_POST]}), encoding="utf-8")

    september = {
        "title": "MicroTAS 2026 and DMF for Multiplexed Sepsis Biomarkers",
        "kind": "newsletter",
        "date": "2026-09",
        "url": SEPTEMBER_URL,
    }
    bundled_november = {
        key: value for key, value in NOVEMBER_POST.items() if key != "id"
    }
    bundled_november["title"] = "An older title"
    post = {**september, "kind": "post", "url": NOVEMBER_URL}
    feed = tmp_path / "feed.json"
    feed.write_text(
        json.dumps({"posts": [bundled_november, september, post]}), encoding="utf-8"
    )

    loaded = read_feed_sources(
        [NewsletterCacheSource(path=str(cache)), JsonFileFeedSource(path=str(feed))]
    )
    shown = sorted((m.kind, m.title) for m in loaded.messages.values())

    assert shown == [
        (
            "newsletter",
            "DMF support multiplexed microRNA profiling for pediatric sepsis",
        ),
        ("newsletter", "MicroTAS 2026 and DMF for Multiplexed Sepsis Biomarkers"),
        # Only newsletters are one per url.
        ("post", "MicroTAS 2026 and DMF for Multiplexed Sepsis Biomarkers"),
    ]
    assert loaded.problems == []

    # The site's title, under the feed file's id: not new again.
    bundled_id = derive_post_id(NOVEMBER_URL, "An older title")

    assert loaded.messages[bundled_id].title == NOVEMBER_POST["title"]
    assert NOVEMBER_POST["id"] not in loaded.messages


def test_with_no_cache_the_feed_files_newsletters_show_alone(tmp_path):
    feed = tmp_path / "feed.json"
    feed.write_text(json.dumps({"posts": [NOVEMBER_POST]}), encoding="utf-8")

    loaded = read_feed_sources(
        [
            NewsletterCacheSource(path=str(tmp_path / "missing.json")),
            JsonFileFeedSource(path=str(feed)),
        ]
    )

    assert [m.url for m in loaded.messages.values()] == [NOVEMBER_URL]
    assert loaded.problems == []
    assert not loaded.all_failed
