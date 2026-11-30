# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""An outage of the joined Redis logs once, not on every retry."""

# Standard library imports.
import logging

# Local imports.
from ..redis_outage import (
    CONSUMER_CONNECTION_ERROR,
    ConsumerOutageFilter,
    RedisOutageReport,
)

OUTAGE_LOGGER = "remote_portal.redis_outage"


def _record(msg, *args, level=logging.CRITICAL):
    return logging.LogRecord("dramatiq", level, __file__, 1, msg, args, None)


def test_an_outage_warns_once_and_logs_its_recovery(caplog):
    outage = RedisOutageReport(name="pi", dialog_after_s=3600)

    with caplog.at_level(logging.INFO, logger=OUTAGE_LOGGER):
        outage.failed("ssh: open failed")
        outage.failed("join lease renewal: refused")
        outage.recovered()
        outage.recovered()

    levels = [record.levelno for record in caplog.records]

    assert levels == [logging.WARNING, logging.INFO]


def test_consumer_connection_errors_and_restarts_are_dropped():
    outage = RedisOutageReport(name="pi", dialog_after_s=3600)
    log_filter = ConsumerOutageFilter(outage)

    error = _record(f"{CONSUMER_CONNECTION_ERROR}: %s", "refused")
    restart = _record("Restarting consumer in %0.2f seconds.", 3.0)
    other = _record("Consumer encountered an unexpected error.")

    assert not log_filter.filter(error)
    assert not log_filter.filter(restart)
    assert log_filter.filter(other)
