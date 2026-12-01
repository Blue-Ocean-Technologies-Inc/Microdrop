# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A lost link's retries go to the supervisor, not to the log."""

# Standard library imports.
import logging
import sys

# Third-party imports.
from dramatiq.errors import ActorNotFound, ConnectionClosed
from redis.exceptions import AuthenticationError, BusyLoadingError
from redis.exceptions import ConnectionError as RedisConnectionError

# Local imports.
from ..redis_outage import LinkOutageFilter, LinkOutageMuting

CONSUMER_LOGGER = "dramatiq.worker.ConsumerThread(default)"


class FakeSupervisor:
    def __init__(self, connected=True):
        self.connected = connected
        self.reports = []

    def link_down(self, detail):
        self.reports.append(detail)
        self.connected = False

    def is_connected(self):
        return self.connected


def _record(msg, *args, name=CONSUMER_LOGGER, error=None, level=logging.CRITICAL):
    exc_info = (type(error), error, None) if error is not None else None

    return logging.LogRecord(name, level, __file__, 1, msg, args, exc_info)


def test_connection_errors_are_reported_and_dropped_whatever_their_text():
    supervisor = FakeSupervisor()
    log_filter = LinkOutageFilter(supervisor)

    consumer_error = _record("anything: %s", ConnectionClosed(OSError("reset")))
    traced = _record(
        "x failed", name="some.module", error=RedisConnectionError("10054")
    )

    assert not log_filter.filter(consumer_error)
    assert not log_filter.filter(traced)
    assert len(supervisor.reports) == 2


def test_consumer_restarts_are_muted_only_while_the_link_is_down():
    supervisor = FakeSupervisor()
    log_filter = LinkOutageFilter(supervisor)
    restart = _record("Restarting consumer in %0.2f seconds.", 3.0)

    assert log_filter.filter(restart)

    supervisor.connected = False

    assert not log_filter.filter(restart)
    assert log_filter.filter(_record("other", name="some.module"))
    assert log_filter.filter(_record("Consumer encountered an unexpected error."))


def test_errors_a_working_link_raises_too_are_logged():
    supervisor = FakeSupervisor()
    log_filter = LinkOutageFilter(supervisor)

    refused_login = _record(
        "x failed", name="some.module", error=AuthenticationError("bad password")
    )
    loading = _record("anything: %s", ConnectionClosed(BusyLoadingError("loading")))

    assert log_filter.filter(refused_login)
    assert log_filter.filter(loading)
    assert supervisor.reports == []


def test_an_undefined_actor_is_logged_once(caplog):
    log_filter = LinkOutageFilter(FakeSupervisor())
    record = _record("whatever %r", "ghost", error=ActorNotFound("ghost"))

    with caplog.at_level(logging.WARNING, logger="remote_portal.redis_outage"):
        assert not log_filter.filter(record)
        assert not log_filter.filter(record)

    assert len(caplog.records) == 1


def test_uncaught_connection_errors_skip_the_traceback(monkeypatch):
    supervisor = FakeSupervisor()
    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda *args: seen.append(args[1]))

    muting = LinkOutageMuting(supervisor)
    muting.install()

    try:
        sys.excepthook(RedisConnectionError, RedisConnectionError("reset"), None)
        sys.excepthook(ValueError, ValueError("bug"), None)

    finally:
        muting.detach()

    assert len(supervisor.reports) == 1
    assert [type(error) for error in seen] == [ValueError]
