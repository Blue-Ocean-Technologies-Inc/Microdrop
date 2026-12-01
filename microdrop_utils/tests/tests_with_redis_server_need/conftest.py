# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Real-Redis tests of microdrop_utils. They run against this process's Redis
endpoint, or the port in ``MICRODROP_TEST_REDIS_PORT`` (a throwaway server),
and are skipped when nothing listens there."""

# Standard library imports.
import os

# Third-party imports.
import pytest
from redis import Redis

# Microdrop utils imports.
from microdrop_utils.broker_server_helpers import is_redis_running, redis_endpoint

#: The Redis database the tests use, so a developer's app state in db 0 stays.
TEST_REDIS_DB = 15


def _test_redis_endpoint():
    host, port = redis_endpoint()
    port = int(os.environ.get("MICRODROP_TEST_REDIS_PORT", port))

    return host, port


def pytest_collection_modifyitems(config, items):

    if is_redis_running(*_test_redis_endpoint()):
        return

    skip_marker = pytest.mark.skip(reason="Redis server not reachable")

    for item in items:
        item.add_marker(skip_marker)


@pytest.fixture
def make_redis_client():
    """Return a factory of clients on the test database, which is emptied
    before and after the test."""
    host, port = _test_redis_endpoint()
    clients = []

    def make():
        client = Redis(
            host=host,
            port=port,
            db=TEST_REDIS_DB,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
        clients.append(client)

        return client

    make().flushdb()

    yield make

    clients[0].flushdb()

    for client in clients:
        client.close()
