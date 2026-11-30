# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Whether another frontend can be mirroring this one.

A mirror sends only then: on a laptop joined to a portable, or on a
portable (a Raspberry Pi, the only host a computer joins) while a computer
holds its join lease. A frontend nobody mirrors snapshots, hashes and
publishes nothing. The lease is read on the caller's thread at most every
``MIRROR_PEER_LEASE_MAX_AGE_S``; a peer's request counts as a lease seen.
"""

# Standard library imports.
import time

# Third-party imports.
from redis import Redis
from redis.exceptions import RedisError

# Enthought library imports.
from traits.api import Any, Bool, Callable, Float, HasTraits

# Microdrop utils imports.
from microdrop_utils.broker_server_helpers import redis_endpoint
from microdrop_utils.remote_join import is_joined_remote
from microdrop_utils.remote_join_keys import JOIN_LEASE_KEY
from microdrop_utils.system_config import is_rpi

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: How long (s) a read of the join lease is trusted: about the input-lock
#: watch's poll, so a fresh join is seen as soon as there.
MIRROR_PEER_LEASE_MAX_AGE_S = 2.0

#: The lease read must not hold the GUI thread on a Redis that is gone.
MIRROR_PEER_REDIS_TIMEOUT_S = 0.5


def _default_redis_client():
    host, port = redis_endpoint()

    return Redis(
        host=host,
        port=port,
        socket_connect_timeout=MIRROR_PEER_REDIS_TIMEOUT_S,
        socket_timeout=MIRROR_PEER_REDIS_TIMEOUT_S,
    )


class MirrorPeerCheck(HasTraits):
    """Says whether a mirror may send; see the module docstring."""

    #: Whether this process joined a portable; injectable for tests.
    joined = Callable(is_joined_remote)

    #: Whether a computer can join this host; injectable for tests.
    joinable = Callable(is_rpi)

    #: Returns a new Redis client; injectable for tests.
    client_factory = Callable(_default_redis_client)

    #: Monotonic clock source; injectable for tests.
    clock = Callable(time.monotonic)

    #: The Redis client, made at the first lease read.
    _client = Any()

    #: The last lease read, and when (``clock`` time) it was made.
    _lease_present = Bool(False)
    _read_at = Float(float("-inf"))

    def peer_present(self):
        """Return whether a mirroring frontend can be listening."""

        if self.joined():
            return True

        if not self.joinable():
            return False

        now = self.clock()

        if now - self._read_at >= MIRROR_PEER_LEASE_MAX_AGE_S:
            self._lease_present = self._read_lease()
            self._read_at = now

        return self._lease_present

    def note_peer(self):
        """Take a peer's request as its lease seen now (any thread)."""
        self.trait_set(_lease_present=True, _read_at=self.clock())

    def _read_lease(self):

        if self._client is None:
            self._client = self.client_factory()

        try:
            return bool(self._client.exists(JOIN_LEASE_KEY))

        except RedisError as exc:
            logger.debug(f"Mirror peer check: could not read the join lease: {exc}")

            return False
