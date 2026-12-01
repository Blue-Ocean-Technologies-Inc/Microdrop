# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Read the remote-join keys off Redis on a daemon thread.

Every ``POLL_INTERVAL_S`` the poller reads the join lease and the input
lock and hands a snapshot to the GUI thread. Lock actions the user asks
for (set, release, override) run on the same thread, on its own Redis
client, before the next read, so the GUI thread never waits on Redis.

While this computer holds the input lock, each poll also refreshes it with
a compare-and-expire against its own value, on the join lease's cadence; a
refresh that finds the lock gone or overridden reports that once and stops.
Stopping the poller releases a lock it still holds.

On the portable, a lease that lapsed or changed hands takes the listener
queue it named with it: the router stops routing to that computer, and its
backlog is deleted rather than replayed should it come back (it re-claims
the lease and registers its routes again). The drop checks the lease again
in the same script, so a computer that came back meanwhile keeps its queue;
a drop that fails is tried again at the next poll.
"""

# Standard library imports.
import queue
import threading

# Third-party imports.
import dramatiq
from redis import Redis
from redis.exceptions import RedisError

# Enthought library imports.
from pyface.api import GUI
from traits.api import Any, Bool, Callable, Enum, Float, HasTraits, Instance, Int, Str

# Microdrop utils imports.
from microdrop_utils.broker_server_helpers import redis_endpoint
from microdrop_utils.dramatiq_pub_sub_helpers import MessageRouterData
from microdrop_utils.remote_join_keys import (
    COMPARE_AND_DELETE_SCRIPT,
    COMPARE_AND_EXPIRE_SCRIPT,
    INPUT_LOCK_KEY,
    INPUT_LOCK_OVERRIDDEN_KEY,
    INPUT_LOCK_OVERRIDDEN_TTL_S,
    JOIN_LEASE_KEY,
    JOIN_LEASE_TTL_S,
    LEASE_QUEUE_FIELD,
    new_input_lock_value,
    parse_holder_value,
)
from microdrop_utils.session_heartbeat import drop_unleased_listener_queue

# Local imports.
from ..consts import (
    LOCK_OVERRIDDEN_NOTICE,
    POLL_INTERVAL_S,
    POLLER_STOP_TIMEOUT_S,
    REDIS_SOCKET_TIMEOUT_S,
    ROLE_CLIENT,
    ROLE_HOST,
)
from ..models.remote_join_status import JoinStatusSnapshot

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def default_redis_client():
    """Return a Redis client on this process's endpoint — on a joined
    computer, the ssh forward to the Pi's Redis."""
    host, port = redis_endpoint()

    return Redis(
        host=host,
        port=port,
        socket_connect_timeout=REDIS_SOCKET_TIMEOUT_S,
        socket_timeout=REDIS_SOCKET_TIMEOUT_S,
    )


class JoinStatusPoller(HasTraits):
    """Poll the remote-join keys and run lock actions off the GUI thread."""

    #: The portable whose Redis was joined, or the computer that joined it.
    role = Enum(ROLE_HOST, ROLE_CLIENT)

    #: Called on the GUI thread with each JoinStatusSnapshot.
    on_snapshot = Callable()

    #: Seconds between polls.
    interval_s = Float(POLL_INTERVAL_S)

    #: Returns a new Redis client; injectable for tests.
    client_factory = Callable(default_redis_client)

    #: Bumped on the GUI thread by every action requested; snapshots carry
    #: the value their poll started with.
    generation = Int()

    #: The polling thread while started.
    _thread = Instance(threading.Thread)

    _stopping = Instance(threading.Event, ())

    #: Set to poll at once instead of at the end of the interval.
    _wake = Instance(threading.Event, ())

    #: Lock actions waiting for the polling thread, as bound methods.
    _actions = Instance(queue.SimpleQueue, ())

    # --- Polling thread only -------------------------------------------------

    #: The input lock value this computer set and still holds; "" for none.
    _own_lock_value = Str()

    #: Why the last lock action failed, for the next snapshot.
    _pending_notice = Str()

    #: Whether a failed read was logged since the last good one.
    _warned = Bool(False)

    #: Host: the listener queue the join lease named at the last read.
    _lease_queue = Str()

    #: Host: drops a listener queue unless the lease names it (broker,
    #: router data, queue), returning whether it did; injectable for tests.
    drop_queue = Callable(drop_unleased_listener_queue)

    #: The compare-and-set scripts, registered on the thread's client.
    _refresh_script = Any()
    _release_script = Any()

    # --- Public interface ----------------------------------------------------

    def start(self):
        """Start polling now and every ``interval_s`` until stopped."""

        if self._thread is not None and self._thread.is_alive():
            return

        self._stopping.clear()
        self._thread = threading.Thread(
            target=self._run, name="remote-join-status", daemon=True
        )
        self._thread.start()

    def stop(self):
        """Stop polling, releasing an input lock this computer holds."""

        if self._thread is None:
            return

        self._stopping.set()
        self._wake.set()
        self._thread.join(POLLER_STOP_TIMEOUT_S)

        if self._thread.is_alive():
            logger.warning("The remote-join poller did not stop in time")

        self._thread = None

    def request_lock(self):
        """Lock the Pi's inputs for this computer (client)."""
        self._request(self._lock)

    def request_unlock(self):
        """Release this computer's lock on the Pi's inputs (client)."""
        self._request(self._unlock)

    def request_override(self):
        """Take the input lock off this Pi, whoever holds it (host)."""
        self._request(self._override)

    # --- Protected interface -------------------------------------------------

    def _request(self, action):
        # Queued before the bump: a poll that saw the new generation has
        # run the action first.
        self._actions.put(action)
        self.generation += 1
        self._wake.set()

    def _run(self):
        client = self.client_factory()
        self._refresh_script = client.register_script(COMPARE_AND_EXPIRE_SCRIPT)
        self._release_script = client.register_script(COMPARE_AND_DELETE_SCRIPT)

        try:
            while not self._stopping.is_set():
                self._wake.clear()
                generation = self.generation

                self._run_pending_actions(client)

                snapshot = self._read_snapshot(client)
                snapshot.generation = generation

                if not self._stopping.is_set():
                    GUI.invoke_later(self.on_snapshot, snapshot)

                self._wake.wait(self.interval_s)

            # No lock of this computer outlives its plugin.
            self._unlock(client)

        except Exception:
            logger.exception("The remote-join poller stopped")

        finally:
            client.close()

    def _run_pending_actions(self, client):
        while True:
            try:
                action = self._actions.get_nowait()

            except queue.Empty:
                return

            action(client)

    def _read_snapshot(self, client):
        snapshot = JoinStatusSnapshot(lock_lost_notice=self._pending_notice)
        self._pending_notice = ""

        try:
            lease, lock, overridden = client.mget(
                JOIN_LEASE_KEY, INPUT_LOCK_KEY, INPUT_LOCK_OVERRIDDEN_KEY
            )

            if self._own_lock_value and not self._still_own_lock(overridden):
                logger.warning(
                    "The input lock on the portable was overridden or expired"
                )
                snapshot.lock_lost_notice = LOCK_OVERRIDDEN_NOTICE

                # An overridden lock was just deleted, if it was still there.
                if overridden is not None:
                    lock = None

        except RedisError as exc:
            if not self._warned:
                logger.warning(f"Could not read the remote-join keys: {exc}")
                self._warned = True

            snapshot.error = str(exc)

            return snapshot

        if self._warned:
            logger.info("The remote-join keys are readable again")

        self._warned = False

        if self.role == ROLE_HOST:
            self._drop_lapsed_lease_queue(lease)

        snapshot.lease_value = lease
        snapshot.lock_value = lock

        return snapshot

    def _drop_lapsed_lease_queue(self, lease):
        """Drop the listener queue of the computer whose lease just went."""
        queue = self._lease_queue
        self._lease_queue = parse_holder_value(lease).get(LEASE_QUEUE_FIELD, "")

        if not queue or queue == self._lease_queue:
            return

        logger.info(f"Join lease of listener queue {queue} gone; dropping it")

        try:
            dropped = self.drop_queue(dramatiq.get_broker(), MessageRouterData(), queue)

        except RedisError as exc:
            logger.warning(f"Could not drop listener queue {queue}: {exc}")
            dropped = False

        # Claimed back meanwhile, or still to drop: watched as the lease's.
        if not dropped:
            self._lease_queue = queue

    def _still_own_lock(self, overridden):
        """Refresh this computer's input lock; False, forgetting it, when it
        is gone or the Pi's user overrode it."""
        value = self._own_lock_value

        if overridden is None and self._refresh_script(
            keys=[INPUT_LOCK_KEY], args=[value, JOIN_LEASE_TTL_S]
        ):
            return True

        # Overridden with our lock still there: it goes too.
        self._release_script(keys=[INPUT_LOCK_KEY], args=[value])
        self._own_lock_value = ""

        return False

    def _lock(self, client):
        value = new_input_lock_value()

        try:
            pipeline = client.pipeline()
            pipeline.set(INPUT_LOCK_KEY, value, ex=JOIN_LEASE_TTL_S)
            pipeline.delete(INPUT_LOCK_OVERRIDDEN_KEY)
            pipeline.execute()

        except RedisError as exc:
            logger.warning(f"Could not lock the portable's inputs: {exc}")
            self._pending_notice = f"Could not lock the portable's inputs: {exc}"

            return

        self._own_lock_value = value
        logger.info("Locked the portable's inputs")

    def _unlock(self, client):
        if not self._own_lock_value:
            return

        try:
            self._release_script(keys=[INPUT_LOCK_KEY], args=[self._own_lock_value])

        except RedisError as exc:
            # It expires JOIN_LEASE_TTL_S after its last refresh anyway.
            logger.warning(f"Could not unlock the portable's inputs: {exc}")

        else:
            logger.info("Unlocked the portable's inputs")

        self._own_lock_value = ""

    def _override(self, client):
        overridden_value = new_input_lock_value()

        try:
            pipeline = client.pipeline()
            pipeline.delete(INPUT_LOCK_KEY)
            pipeline.set(
                INPUT_LOCK_OVERRIDDEN_KEY,
                overridden_value,
                ex=INPUT_LOCK_OVERRIDDEN_TTL_S,
            )
            pipeline.execute()

        except RedisError as exc:
            logger.error(f"Could not unlock this portable's inputs: {exc}")

            return

        logger.info("This portable's inputs were unlocked here")
