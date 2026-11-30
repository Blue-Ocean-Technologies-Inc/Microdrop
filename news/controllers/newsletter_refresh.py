# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keeps the fetched newsletters current while MicroDrop runs.

At start, and every NEWSLETTERS_CHECK_INTERVAL_MS after, a worker thread
fetches the newsletters page if a fetch is due
(``services.newsletters.refresh_newsletters_if_due``), at most once a day
in a session even when the cache cannot record the attempt. When the
cached newsletters changed, the feed's sources are read again on that
thread and shown on the GUI thread through the controller's
``show_loaded``: the drawer rebuilds, and a new newsletter toasts like any
later arrival. On the first fetch, the site's older newsletters are
recorded as seen first, so only the newest one toasts.
"""

# Standard library imports.
import datetime
from threading import Thread

# Enthought library imports.
from pyface.api import GUI
from pyface.qt import QtWidgets
from pyface.timer.api import CallbackTimer
from traits.api import Any, Bool, Date, HasTraits, Instance

# Local imports.
from ..consts import NEWSLETTER_KIND, NEWSLETTERS_CHECK_INTERVAL_MS
from ..services.newsletters import refresh_newsletters_if_due
from ..services.seen_state import NewsSeenState
from .feed_controller import SciBotsFeedController, read_feed_sources

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class NewsletterRefresh(HasTraits):
    """Fetches the newsletters when due and shows them in the feed."""

    #: The feed whose sources include the newsletters cache.
    controller = Instance(SciBotsFeedController)

    #: What has been seen: a first fetch's backlog is recorded in it.
    state = Instance(NewsSeenState)

    #: Looks again every NEWSLETTERS_CHECK_INTERVAL_MS; None once stopped.
    _timer = Any()

    #: Whether a check is under way on its worker thread.
    _checking = Bool(False)

    #: The day of the last check: one a day, so a cache that cannot be
    #: saved never makes the hourly check fetch again.
    _checked_on = Date()

    #: Set by stop: nothing more is checked or shown, and the worker thread
    #: no longer calls back into a GUI that may be gone.
    _stopped = Bool(False)

    def start(self):
        """Check now, and keep checking while the app runs."""
        self.check()

        self._timer = CallbackTimer(
            interval=NEWSLETTERS_CHECK_INTERVAL_MS / 1000, callback=self.check
        )
        self._timer.start()

    def stop(self):
        self._stopped = True

        if self._timer is not None:
            self._timer.stop()
            self._timer = None

    def check(self):
        """Fetch on a worker thread if due; one check at a time, and one a
        day."""
        today = datetime.date.today()

        if self._stopped or self._checking or self._checked_on == today:
            return

        self._checking = True
        self._checked_on = today

        Thread(
            target=self._check_in_background,
            args=(today,),
            name="check newsletters",
            daemon=True,
        ).start()

    def _check_in_background(self, today):
        loaded, backlog_urls = None, []

        try:
            result = refresh_newsletters_if_due(today=today)

            if result.changed:
                loaded = read_feed_sources(self.controller.sources)
                backlog_urls = result.backlog_urls

        # The feed must never fail over its newsletters: whatever went wrong
        # is logged, and the feed keeps what it shows.
        except Exception as error:
            logger.error(f"Checking for new newsletters failed: {error}")

        # After shutdown there is no event loop to call back into, and
        # invoke_later would raise on this thread.
        if self._stopped or QtWidgets.QApplication.instance() is None:
            return

        GUI.invoke_later(self._checked, loaded, backlog_urls)

    def _checked(self, loaded, backlog_urls):
        """On the GUI thread: show ``loaded``, the sources read again after
        the newsletters changed, unless stopped meanwhile."""
        self._checking = False

        if loaded is None or self._stopped:
            return

        self._mark_backlog_seen(loaded, backlog_urls)
        self.controller.show_loaded(loaded)

    def _mark_backlog_seen(self, loaded, backlog_urls):
        """Record the newsletters at ``backlog_urls`` as seen before they
        are shown, so they do not toast; those the feed already shows keep
        their own state."""

        if self.state is None or not backlog_urls:
            return

        shown = {post.id for post in self.controller.model.posts}
        backlog = [
            post_id
            for post_id, message in loaded.messages.items()
            if message.kind == NEWSLETTER_KIND
            and message.url in backlog_urls
            and post_id not in shown
        ]

        self.state.mark_seen(backlog)
