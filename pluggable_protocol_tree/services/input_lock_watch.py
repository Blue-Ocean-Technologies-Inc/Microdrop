# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Who is joined to the portable, and who holds its input lock.

The protocol tree decides from these which side is in charge of the
protocol: the joined laptop while it holds the input lock, the portable
otherwise. The keys are raw keys on the portable's Redis
(``microdrop_utils.remote_join_keys``); a daemon thread reads them every
``PROTOCOL_LOCK_POLL_INTERVAL_S`` so the GUI thread never waits on Redis.
An overridden lock counts as no lock.
"""

# Standard library imports.
import threading

# Third-party imports.
from redis import Redis
from redis.exceptions import RedisError

# Enthought library imports.
from traits.api import Bool, Callable, Float, HasTraits, Instance, Str

# Microdrop package imports.
from pluggable_protocol_tree.consts import PROTOCOL_LOCK_POLL_INTERVAL_S

# Microdrop utils imports.
from microdrop_utils.broker_server_helpers import redis_endpoint
from microdrop_utils.remote_join_keys import (
    INPUT_LOCK_KEY,
    INPUT_LOCK_OVERRIDDEN_KEY,
    JOIN_LEASE_KEY,
    parse_holder_value,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def _default_redis_client():
    host, port = redis_endpoint()

    return Redis(host=host, port=port, socket_connect_timeout=2, socket_timeout=2)


class InputLockWatch(HasTraits):
    #: Host name of the computer joined to the portable; "" for none.
    lease_host = Str()

    #: Host name of the computer holding the portable's input lock; "" when
    #: unlocked or overridden.
    lock_host = Str()

    #: Seconds between reads.
    interval_s = Float(PROTOCOL_LOCK_POLL_INTERVAL_S)

    #: Returns a new Redis client; injectable for tests.
    client_factory = Callable(_default_redis_client)

    _thread = Instance(threading.Thread)

    _stopping = Instance(threading.Event, ())

    #: Whether a failed read was logged since the last good one.
    _warned = Bool(False)

    def start(self):
        """Read the keys now and every ``interval_s`` until stopped."""

        if self._thread is not None and self._thread.is_alive():
            return

        self._stopping.clear()
        self._thread = threading.Thread(
            target=self._run, name="protocol-tree-lock-watch", daemon=True
        )
        self._thread.start()

    def stop(self):
        self._stopping.set()

    def read_lock_host(self):
        """Read the lock holder now (any thread); "" when unlocked,
        overridden or unreadable."""
        client = self.client_factory()

        try:
            return self._read(client)[1]

        except RedisError as exc:
            logger.warning(f"Protocol tree: could not read the input lock: {exc}")

            return ""

        finally:
            client.close()

    def _run(self):
        client = self.client_factory()

        try:
            while not self._stopping.is_set():
                self._poll(client)
                self._stopping.wait(self.interval_s)

        finally:
            client.close()

    def _poll(self, client):
        try:
            lease_host, lock_host = self._read(client)

        except RedisError as exc:
            if not self._warned:
                logger.warning(f"Protocol tree: could not read the join keys: {exc}")
                self._warned = True

            return

        self._warned = False

        if (lease_host, lock_host) != (self.lease_host, self.lock_host):
            logger.info(
                f"Protocol tree: joined by '{lease_host}', input lock held by "
                f"'{lock_host}'"
            )
            self.trait_set(lease_host=lease_host, lock_host=lock_host)

    @staticmethod
    def _read(client):
        lease, lock, overridden = client.mget(
            JOIN_LEASE_KEY, INPUT_LOCK_KEY, INPUT_LOCK_OVERRIDDEN_KEY
        )
        lease_host = str(parse_holder_value(lease).get("host", ""))
        lock_host = str(parse_holder_value(lock).get("host", ""))

        return lease_host, "" if overridden is not None else lock_host
