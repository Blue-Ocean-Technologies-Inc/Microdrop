# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keep a joined Pi's outage to one warning, not one traceback per retry.

While the Pi's Redis does not answer, every client here retries on its
own: each dramatiq consumer logs a CRITICAL error and a restart every few
seconds, and a caller that does not expect the error lets it escape with a
full traceback. All of it goes to the join's link supervisor instead, which
logs one warning when the link goes and one line when it is back.

What is muted is told by its exception type: a connection error is
reported to the supervisor and dropped. The one exception is the
consumers' restart line, which carries no error; it is dropped while the
link is down. Errors redis raises as connection errors that a working link
also raises (a refused login, a Redis still loading, a full pool) are
logged as usual.
"""

# Standard library imports.
import logging
import sys
import threading

# Third-party imports.
from dramatiq import Middleware
from dramatiq.errors import ActorNotFound, BrokerConnectionError
from redis.exceptions import AuthenticationError, BusyLoadingError, MaxConnectionsError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: The errors a lost link to the Pi's Redis raises in a client here.
LINK_ERRORS = (BrokerConnectionError, RedisConnectionError, RedisTimeoutError)

#: Connection errors by type that a link which is up raises too.
NOT_LINK_ERRORS = (AuthenticationError, BusyLoadingError, MaxConnectionsError)

#: dramatiq's consumer loggers, one per queue (``ConsumerThread(<queue>)``).
CONSUMER_LOGGER_PREFIX = "dramatiq.worker.ConsumerThread"

#: The format string of a dramatiq consumer's restart line.
CONSUMER_RESTART_MSG = "Restarting consumer in %0.2f seconds."

#: The logger traits reports a failed notification handler on.
TRAITS_LOGGER = "traits"


def record_errors(record):
    """Return the exceptions a log record carries, as exc_info or as args."""
    errors = [record.exc_info[1]] if record.exc_info else []
    args = record.args if isinstance(record.args, tuple) else ()

    return errors + [arg for arg in args if isinstance(arg, BaseException)]


def is_link_error(error):
    """Return whether ``error`` says the link to the Pi's Redis is lost.

    dramatiq wraps the redis error a consumer hit in its first argument.
    """

    if not isinstance(error, LINK_ERRORS):
        return False

    wrapped = error.args[0] if error.args else None
    cause = wrapped if isinstance(wrapped, BaseException) else error

    return not isinstance(cause, NOT_LINK_ERRORS)


class LinkOutageFilter(logging.Filter):
    """Report the records of a lost link to the supervisor and drop them.

    Also logs once per actor, without the traceback, a message a joined GUI
    consumed for an actor it does not run.
    """

    def __init__(self, supervisor):
        super().__init__()

        self.supervisor = supervisor
        self._undefined_actors = set()

    def filter(self, record):
        errors = record_errors(record)
        link_error = next((error for error in errors if is_link_error(error)), None)

        if link_error is not None:
            self.supervisor.link_down(f"{record.name}: {link_error}")

            return False

        if any(isinstance(error, ActorNotFound) for error in errors):
            self._log_undefined_actor(record)

            return False

        # A consumer restarting after the outage's connection error.
        restarting = (
            record.name.startswith(CONSUMER_LOGGER_PREFIX)
            and record.msg == CONSUMER_RESTART_MSG
        )

        return not restarting or self.supervisor.is_connected()

    def _log_undefined_actor(self, record):
        actor_name = record.args[0] if record.args else "?"

        if actor_name in self._undefined_actors:
            return

        self._undefined_actors.add(actor_name)
        logger.warning(
            f"A message for actor {actor_name!r}, which this joined GUI does "
            "not run, reached its queue and was dead-lettered"
        )


class LinkOutageMuting(Middleware):
    """Mute a lost link's retries for as long as the join runs.

    The filter goes on each dramatiq consumer's logger as the broker
    declares its queue, and on traits' handler-failure logger. An error
    nothing caught, in a Qt slot or a thread, goes to the excepthooks.
    """

    def __init__(self, supervisor):
        self.supervisor = supervisor
        self.log_filter = LinkOutageFilter(supervisor)
        self.loggers = []

        self._previous_excepthook = None
        self._previous_threading_excepthook = None

    def install(self):
        """Filter traits' logger and take over the excepthooks."""
        self._attach(TRAITS_LOGGER)

        self._previous_excepthook = sys.excepthook
        self._previous_threading_excepthook = threading.excepthook
        sys.excepthook = self._excepthook
        threading.excepthook = self._threading_excepthook

    def detach(self):
        """Remove the filter and give the excepthooks back."""

        for muted_logger in self.loggers:
            muted_logger.removeFilter(self.log_filter)

        self.loggers = []

        if self._previous_excepthook is not None:
            sys.excepthook = self._previous_excepthook
            threading.excepthook = self._previous_threading_excepthook
            self._previous_excepthook = None

    def after_declare_queue(self, broker, queue_name):
        self._attach(f"{CONSUMER_LOGGER_PREFIX}({queue_name})")

    def after_declare_delay_queue(self, broker, queue_name):
        self._attach(f"{CONSUMER_LOGGER_PREFIX}({queue_name})")

    def _attach(self, name):
        # Third-party loggers, not one of this repo's modules.
        muted_logger = logging.getLogger(name)

        if muted_logger not in self.loggers:
            muted_logger.addFilter(self.log_filter)
            self.loggers.append(muted_logger)

    def _excepthook(self, exc_type, exc_value, exc_traceback):
        """Qt slots and timers that run again on every retry land here."""

        if is_link_error(exc_value):
            self.supervisor.link_down(f"uncaught: {exc_value}")
            logger.debug(f"Uncaught while the Pi is unreachable: {exc_value!r}")

            return

        self._previous_excepthook(exc_type, exc_value, exc_traceback)

    def _threading_excepthook(self, args):
        """A thread ends only once: say which one, without the traceback."""

        if is_link_error(args.exc_value):
            thread_name = args.thread.name if args.thread else "a thread"

            self.supervisor.link_down(f"{thread_name}: {args.exc_value}")
            logger.warning(
                f"Thread {thread_name} stopped: the Pi's Redis went away "
                f"({args.exc_value})"
            )

            return

        self._previous_threading_excepthook(args)
