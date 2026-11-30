# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Report a joined portable's Redis going away once, not on every retry.

While the Pi's Redis does not answer, every client here retries on its
own: the ssh forward prints a refused channel per connection attempt, each
dramatiq consumer logs a CRITICAL error and a restart every few seconds,
and the join lease renewal fails. They all feed one RedisOutageReport,
which logs one warning when the outage starts and one line when Redis
answers again, and tells the user once when it outlasts the join lease.
"""

# Standard library imports.
import logging
import threading
import time

# Third-party imports.
from dramatiq import Middleware

# Enthought library imports.
from traits.api import Any, Bool, Float, HasTraits, Str

# Microdrop utils imports.
from microdrop_utils.remote_join_keys import JOIN_LEASE_TTL_S

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: The ssh forward's line for a connection the Pi refused (Redis down).
SSH_CHANNEL_OPEN_FAILED = "open failed"

#: The format strings of the dramatiq consumer records the outage replaces.
CONSUMER_CONNECTION_ERROR = "Consumer encountered a connection error"
CONSUMER_RESTARTING = "Restarting consumer"
CONSUMER_UNDEFINED_ACTOR = "Received message for undefined actor"


class RedisOutageReport(HasTraits):
    """One warning per outage of the joined Redis, one line on recovery."""

    #: The saved connection's name for the Pi.
    name = Str()

    #: Seconds of outage after which the user is told the portable went away.
    dialog_after_s = Float(JOIN_LEASE_TTL_S)

    #: ``time.monotonic()`` when the outage began; None while Redis answers.
    _since = Any()

    #: Whether the user was told about the current outage.
    _dialog_shown = Bool(False)

    #: Guards the outage state: every reporter runs on a thread of its own.
    _lock = Any(factory=threading.Lock)

    def failed(self, detail):
        """Note a failed connection; ``detail`` says which one."""
        now = time.monotonic()

        with self._lock:
            first = self._since is None

            if first:
                self._since = now

            show_dialog = (
                not first
                and not self._dialog_shown
                and now - self._since > self.dialog_after_s
            )

            if show_dialog:
                self._dialog_shown = True

        if first:
            logger.warning(
                f"{self.name}'s Redis is unreachable ({detail}); retrying until "
                "it answers"
            )

        if show_dialog:
            self._tell_portable_went_away()

    def recovered(self):
        """Note a connection that worked again."""

        with self._lock:
            since = self._since
            self._since = None
            self._dialog_shown = False

        if since is not None:
            logger.info(
                f"{self.name}'s Redis answers again after "
                f"{time.monotonic() - since:.0f} s"
            )

    def _tell_portable_went_away(self):
        message = (
            f"{self.name} went away: its MicroDrop has not answered for over "
            f"{self.dialog_after_s:.0f} s. This window keeps retrying; once "
            f"{self.name} is back, close it and join again from the remote portal "
            "if it does not recover."
        )

        logger.warning(message)

        # Lazy: this module is imported before any plugin or Qt module.
        from pyface.api import GUI

        from microdrop_application.dialogs.pyface_wrapper import warning

        GUI.invoke_later(
            warning, None, message, title="Portable unreachable", cancel=False
        )


class ConsumerOutageFilter(logging.Filter):
    """Feed dramatiq consumer connection errors to the outage report.

    Also logs once per actor, without the traceback, a message a joined GUI
    consumed for an actor it does not run.
    """

    def __init__(self, outage):
        super().__init__()

        self.outage = outage
        self._undefined_actors = set()

    def filter(self, record):
        text = str(record.msg)

        if text.startswith(CONSUMER_CONNECTION_ERROR):
            self.outage.failed(f"dramatiq consumer: {record.getMessage()}")

            return False

        if text.startswith(CONSUMER_UNDEFINED_ACTOR):
            actor_name = record.args[0] if record.args else "?"

            if actor_name not in self._undefined_actors:
                self._undefined_actors.add(actor_name)
                logger.warning(
                    f"A message for actor {actor_name!r}, which this joined GUI "
                    "does not run, reached its queue and was dead-lettered"
                )

            return False

        return not text.startswith(CONSUMER_RESTARTING)


class ConsumerLogFilterMiddleware(Middleware):
    """Attach a filter to each dramatiq consumer's logger.

    dramatiq names a consumer's logger after its queue, so the loggers to
    filter are known only as the broker declares the queues.
    """

    def __init__(self, log_filter):
        self.log_filter = log_filter
        self.loggers = []

    def after_declare_queue(self, broker, queue_name):
        self._attach(queue_name)

    def after_declare_delay_queue(self, broker, queue_name):
        self._attach(queue_name)

    def detach(self):
        """Remove the filter from every consumer logger it was attached to."""

        for consumer_logger in self.loggers:
            consumer_logger.removeFilter(self.log_filter)

        self.loggers = []

    def _attach(self, queue_name):
        # dramatiq's own logger, not one of this repo's modules.
        consumer_logger = logging.getLogger(
            f"dramatiq.worker.ConsumerThread({queue_name})"
        )

        if consumer_logger not in self.loggers:
            consumer_logger.addFilter(self.log_filter)
            self.loggers.append(consumer_logger)
