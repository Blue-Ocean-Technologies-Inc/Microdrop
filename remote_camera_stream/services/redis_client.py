# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The plugin's own Redis clients, apart from the Dramatiq broker's."""

# Third-party imports.
from redis import Redis

# Microdrop utils imports.
from microdrop_utils.broker_server_helpers import redis_endpoint

# Local imports.
from ..consts import READER_SOCKET_TIMEOUT_S, REDIS_SOCKET_TIMEOUT_S


def new_redis_client(socket_timeout_s=REDIS_SOCKET_TIMEOUT_S):
    """Return a bytes Redis client on this process's endpoint — on a joined
    computer, the ssh forward to the Pi's Redis."""
    host, port = redis_endpoint()

    return Redis(
        host=host,
        port=port,
        socket_connect_timeout=REDIS_SOCKET_TIMEOUT_S,
        socket_timeout=socket_timeout_s,
    )


def new_stream_reader_client():
    """Return a client whose socket outwaits a blocking stream read."""
    return new_redis_client(READER_SOCKET_TIMEOUT_S)
