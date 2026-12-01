# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keep a join's link to the Pi up: the ssh forward, the lease, the epoch.

The ssh forward exits when the link drops for 15 s, and the Pi's Redis goes
away while its MicroDrop restarts. The supervisor notices either (the
forward's exit or refused channels, a failed lease renewal, a client
reporting a lost connection), restarts the forward with backoff on the same
local port — every Redis client here is pinned to it — and once the Pi's
Redis answers again re-claims the join lease and fires ``relinked``.

Only one computer joins a Pi: when another one took the lease meanwhile,
the supervisor stops and the user is told.

The Pi's app epoch says whether its Redis was wiped (a restart) and with it
this process's routes; a lease that lapsed is pruned with its routes by the
Pi too. Either way ``relinked`` carries True so the router puts them back.

Each outage logs one warning and one line on recovery; the retries between
them log nothing above debug. Reports arriving just after a relink are the
outage's stragglers and are ignored. A relink the router could not finish
(``restore_failed``) takes the link down again, and the next relink
restores everything.
"""

# Standard library imports.
import subprocess
import threading
import time

# Third-party imports.
from redis.exceptions import RedisError

# Enthought library imports.
from traits.api import (
    Any,
    Bool,
    Callable,
    Float,
    HasTraits,
    Instance,
    Int,
    List,
    Str,
    observe,
)

# Microdrop utils imports.
from microdrop_utils.remote_join import (
    LINK_CONNECTED,
    LINK_LOST,
    LINK_RECONNECTING,
    JoinLink,
)
from microdrop_utils.remote_join_keys import (
    APP_EPOCH_KEY,
    COMPARE_AND_EXPIRE_SCRIPT,
    JOIN_LEASE_KEY,
    JOIN_LEASE_TTL_S,
)

# Local imports.
from .consts import (
    BACKLOG_STALE_AFTER_S,
    FORWARD_BACKOFF_S,
    LINK_DOWN_DEBOUNCE_S,
    LINK_LOST_AFTER_S,
    SSH_CHANNEL_OPEN_FAILED,
    STOP_TIMEOUT_S,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class ReconnectBackoff(HasTraits):
    """Delays between reconnection attempts, growing to the last one."""

    #: The delays (s), in order; the last repeats.
    delays_s = List(Float, value=list(FORWARD_BACKOFF_S))

    #: Attempts made since the last reset.
    attempts = Int()

    def next_delay(self):
        """Return the delay before the next attempt, and count it."""
        delay = self.delays_s[min(self.attempts, len(self.delays_s) - 1)]
        self.attempts += 1

        return delay

    def reset(self):
        """Start again from the first delay."""
        self.attempts = 0


class JoinLinkSupervisor(HasTraits):
    """Bring a joined Pi back after its link or its MicroDrop went away."""

    #: The saved connection's name for the Pi.
    name = Str()

    #: The state every plugin observes.
    link = Instance(JoinLink, ())

    #: Starts the ssh forward on the join's local port and returns its
    #: process; raises OSError when ssh cannot run.
    start_forward = Callable()

    #: Returns a Redis client on the forward's end here.
    client_factory = Callable()

    #: This computer's join lease value.
    lease_value = Str()

    #: Called once, with the holder's raw lease value, when another
    #: computer took the Pi.
    on_lease_taken = Callable()

    #: The Pi's app epoch when last seen; None when its MicroDrop sets none.
    epoch = Any()

    #: Seconds between lease renewals while connected.
    renew_interval_s = Float(JOIN_LEASE_TTL_S / 3)

    #: Seconds of outage after which the link counts as lost.
    lost_after_s = Float(LINK_LOST_AFTER_S)

    backoff = Instance(ReconnectBackoff, ())

    #: ``time.monotonic``-like clock; injectable for tests.
    clock = Callable(time.monotonic)

    #: ``time.time``-like clock for ``link.since``; injectable for tests.
    wall_clock = Callable(time.time)

    #: The forward's process; replaced on every restart.
    process = Any()

    #: The forward's last output line, for an error message.
    last_output = Str()

    #: ``clock()`` when the current outage began.
    _down_since = Float()

    #: Whether the start failure of the forward was logged this outage.
    _start_failure_logged = Bool(False)

    #: Whether the forward was started again this outage.
    _forward_restarted = Bool(False)

    #: ``clock()`` until which a lost-link report is a straggler.
    _debounce_until = Float()

    #: ``_down_since`` of the outage the last relink ended.
    _relink_outage_began = Float()

    #: Whether the router could not restore after the last relink: the
    #: next one restores everything.
    _retry_restore = Bool(False)

    _client = Any()

    _renew_script = Any()

    _thread = Instance(threading.Thread)

    _stopping = Instance(threading.Event, ())

    #: Set to run the next pass at once.
    _wake = Instance(threading.Event, ())

    #: Guards the state change of ``link_down`` against the thread's own.
    _lock = Any(factory=threading.Lock)

    # --- Public interface ----------------------------------------------------

    def adopt(self, process):
        """Take ``process`` as the running forward and relay its output."""
        self.process = process

        threading.Thread(
            target=self._relay_output,
            args=(process,),
            name=f"ssh-forward-{self.name}",
            daemon=True,
        ).start()

    def claim(self):
        """Claim the join lease and note the Pi's epoch.

        Returns
        -------
        bytes or None
            The holder's lease value when another computer holds it; None
            once it is this computer's.
        """
        client = self._redis()

        if client.set(JOIN_LEASE_KEY, self.lease_value, nx=True, ex=JOIN_LEASE_TTL_S):
            self.epoch = client.get(APP_EPOCH_KEY)
            logger.info(f"Join lease claimed on {self.name}")

            return None

        return client.get(JOIN_LEASE_KEY)

    def start(self):
        """Renew the lease and watch the link until stopped."""
        self._set_state(LINK_CONNECTED)
        self._thread = threading.Thread(
            target=self._run, name=f"join-link-{self.name}", daemon=True
        )
        self._thread.start()

    def stop(self):
        """Stop supervising; the forward is left to ``stop_forward``."""
        self._stopping.set()
        self._wake.set()

        if self._thread is not None:
            self._thread.join(STOP_TIMEOUT_S)

    def stop_forward(self):
        """Close the forward; kill it when it does not go in time."""
        self._stopping.set()
        process = self.process

        if process is None or process.poll() is not None:
            return

        process.terminate()

        try:
            process.wait(timeout=STOP_TIMEOUT_S)

        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def link_down(self, detail):
        """Note that a client here lost the Pi's Redis; ``detail`` says how.

        Any thread may call it. Only the first report of an outage is
        logged, as its one warning; one within ``LINK_DOWN_DEBOUNCE_S`` of a
        relink is a straggler of the outage it ended. Before ``start`` the
        join itself waits for the Pi and reports a failure.
        """
        supervising = self._thread is not None and not self._stopping.is_set()

        if not supervising or self.link.taken:
            return

        with self._lock:
            if self.link.state != LINK_CONNECTED:
                return

            if self.clock() < self._debounce_until:
                logger.debug(f"Late report of the last outage ignored: {detail}")

                return

            self._down_since = self.clock()
            self._start_failure_logged = False
            self._forward_restarted = False
            self.backoff.reset()
            self.link.detail = detail
            self._set_state(LINK_RECONNECTING)

        logger.warning(
            f"{self.name}'s MicroDrop is unreachable ({detail}); reconnecting"
        )
        self._wake.set()

    def is_connected(self):
        """Return whether the Pi's Redis answers, as last seen."""
        return self.link.state == LINK_CONNECTED

    def run_once(self):
        """Run one pass: renew while connected, else try to reconnect.

        Returns
        -------
        float or None
            Seconds until the next pass; None once the supervisor stops for
            good (another computer took the Pi).
        """

        if self.link.taken:
            return None

        if self.link.state == LINK_CONNECTED:
            self._renew()

        else:
            self._reconnect()

        if self.link.taken:
            return None

        if self.link.state == LINK_CONNECTED:
            return self.renew_interval_s

        return self.backoff.next_delay()

    # --- Connected -----------------------------------------------------------

    def _renew(self):
        try:
            client = self._redis()
            renewed = self._renew_script(
                keys=[JOIN_LEASE_KEY], args=[self.lease_value, JOIN_LEASE_TTL_S]
            )
            epoch = client.get(APP_EPOCH_KEY)

        except RedisError as exc:
            self.link_down(f"join lease renewal: {exc}")

            return

        if not renewed:
            # The lease lapsed while the link looked fine (this computer
            # slept): the Pi dropped this process's routes with it.
            self._claim_again(epoch)

        elif epoch != self.epoch:
            logger.info(f"{self.name}'s MicroDrop restarted between two checks")
            self._relinked(epoch, routes_lost=True)

    # --- Reconnecting --------------------------------------------------------

    def _reconnect(self):
        self._mark_lost_when_due()

        if not self._forward_running():
            return

        try:
            client = self._redis()
            client.ping()
            epoch = client.get(APP_EPOCH_KEY)

        except RedisError as exc:
            logger.debug(f"{self.name}'s Redis does not answer yet: {exc}")

            return

        # Redis is back before the Pi's MicroDrop has started on it.
        if self.epoch is not None and epoch is None:
            logger.debug(f"{self.name}'s Redis answers; its MicroDrop is starting")

            return

        try:
            renewed = self._renew_script(
                keys=[JOIN_LEASE_KEY], args=[self.lease_value, JOIN_LEASE_TTL_S]
            )

        except RedisError as exc:
            logger.debug(f"Join lease renewal on {self.name} failed: {exc}")

            return

        if renewed:
            self._relinked(epoch, routes_lost=epoch != self.epoch)

        else:
            self._claim_again(epoch)

    def _forward_running(self):
        """Return whether the forward runs, restarting it when it exited."""
        process = self.process

        if process is not None and process.poll() is None:
            return True

        try:
            process = self.start_forward()

        except OSError as exc:
            if not self._start_failure_logged:
                logger.info(f"Could not restart the ssh forward to {self.name}: {exc}")
                self._start_failure_logged = True

            return False

        logger.debug(f"ssh forward to {self.name} restarted")
        self.adopt(process)
        self._forward_restarted = True

        # The next pass finds out whether it holds; a fresh one needs a
        # moment before it forwards.
        return False

    def _mark_lost_when_due(self):
        if self.link.state != LINK_RECONNECTING:
            return

        outage_s = self.clock() - self._down_since

        if outage_s <= self.lost_after_s:
            return

        with self._lock:
            self._set_state(LINK_LOST)

        logger.info(
            f"Link to {self.name} lost: no answer for {outage_s:.0f} s; still retrying"
        )

    # --- Lease ---------------------------------------------------------------

    def _claim_again(self, epoch):
        """Claim a lapsed lease, or stop when another computer holds it."""

        try:
            client = self._redis()
            claimed = client.set(
                JOIN_LEASE_KEY, self.lease_value, nx=True, ex=JOIN_LEASE_TTL_S
            )
            holder_value = None if claimed else client.get(JOIN_LEASE_KEY)

        except RedisError as exc:
            self.link_down(f"join lease claim: {exc}")

            return

        if claimed:
            logger.info(f"Join lease re-claimed on {self.name}: it had lapsed")
            self._relinked(epoch, routes_lost=True)

            return

        # Lapsed again between the two calls: claimed on the next pass.
        if holder_value is None:
            return

        logger.warning(f"Join lease on {self.name} taken by another computer")

        with self._lock:
            self.link.taken = True
            self._set_state(LINK_LOST)

        self.on_lease_taken(holder_value)

    def _relinked(self, epoch, routes_lost):
        was_down = self.link.state != LINK_CONNECTED
        outage_began = self._down_since if was_down else self.clock()
        outage_s = self.clock() - outage_began

        # Routes a failed restore may have left half registered go back too.
        routes_lost = routes_lost or self._retry_restore
        backlog_stale = (
            routes_lost or self._forward_restarted or outage_s > BACKLOG_STALE_AFTER_S
        )

        self.epoch = epoch
        self._retry_restore = False
        self._forward_restarted = False
        self._relink_outage_began = outage_began
        self._debounce_until = self.clock() + LINK_DOWN_DEBOUNCE_S

        with self._lock:
            self.link.detail = ""
            self._set_state(LINK_CONNECTED)

        if was_down:
            logger.info(
                f"{self.name}'s MicroDrop answers again after {outage_s:.0f} s"
                f"{'; it restarted or dropped this computer' if routes_lost else ''}"
            )

        self.link.backlog_stale = backlog_stale
        self.link.relinked = routes_lost

        # Only a finished restore ends the outage's backoff.
        if self.link.state == LINK_CONNECTED:
            self.backoff.reset()

    @observe("link:restore_failed")
    def _restore_failed(self, event):
        """Take the link down again: the relink did not restore this
        process. The outage goes on from where it began, with its backoff."""

        with self._lock:
            if self.link.taken or self.link.state != LINK_CONNECTED:
                return

            self._retry_restore = True
            self._down_since = self._relink_outage_began
            self.link.detail = event.new
            self._set_state(LINK_RECONNECTING)

        logger.warning(
            f"{self.name}'s MicroDrop answers, but this window could not catch "
            f"up ({event.new}); retrying"
        )

    # --- Threads -------------------------------------------------------------

    def _redis(self):
        if self._client is None:
            self._client = self.client_factory()
            self._renew_script = self._client.register_script(COMPARE_AND_EXPIRE_SCRIPT)

        return self._client

    def _set_state(self, state):
        if self.link.state == state and self.link.since:
            return

        self.link.trait_set(state=state, since=self.wall_clock())

    def _run(self):
        try:
            while not self._stopping.is_set():
                self._wake.clear()
                delay_s = self.run_once()

                if delay_s is None:
                    return

                self._wake.wait(delay_s)

        except Exception:
            logger.exception(f"The join link supervisor for {self.name} stopped")

        finally:
            if self._client is not None:
                self._client.close()

    def _relay_output(self, process):
        """Log the forward's output, then report its exit as a lost link.

        A channel the Pi refused (its Redis is down) is printed once per
        connection attempt of every client here: debug only.
        """

        for line in process.stdout:
            text = line.decode(errors="replace").rstrip()

            if not text:
                continue

            self.last_output = text

            if SSH_CHANNEL_OPEN_FAILED in text:
                self.link_down(f"ssh: {text}")
                logger.debug(f"[{self.name} ssh] {text}")

            elif self.is_connected():
                logger.info(f"[{self.name} ssh] {text}")

            else:
                logger.debug(f"[{self.name} ssh] {text}")

        exit_code = process.wait()

        if process is self.process:
            self.link_down(f"the ssh forward exited ({exit_code})")
