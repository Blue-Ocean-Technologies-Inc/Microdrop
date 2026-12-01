# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The join link supervisor's state machine, backoff and epoch check."""

# Standard library imports.
import logging
import threading

# Third-party imports.
from redis.exceptions import ConnectionError as RedisConnectionError

# Enthought library imports.
from traits.api import HasTraits, Instance, Int, List, observe

# Microdrop utils imports.
from microdrop_utils.remote_join import (
    LINK_CONNECTED,
    LINK_LOST,
    LINK_RECONNECTING,
    JoinLink,
)
from microdrop_utils.remote_join_keys import APP_EPOCH_KEY, JOIN_LEASE_KEY

# Local imports.
from ..join_link import JoinLinkSupervisor, ReconnectBackoff

SUPERVISOR_LOGGER = "remote_portal.join_link"
OURS = "ours"


class FakeRedis:
    """The few commands the supervisor sends, on a dict."""

    def __init__(self, keys=None):
        self.keys = dict(keys or {})
        self.down = False

    def _check(self):
        if self.down:
            raise RedisConnectionError("refused")

    def ping(self):
        self._check()

        return True

    def get(self, key):
        self._check()

        return self.keys.get(key)

    def set(self, key, value, nx=False, ex=None):
        self._check()

        if nx and key in self.keys:
            return None

        self.keys[key] = value

        return True

    def register_script(self, script):
        def compare_and_expire(keys, args):
            self._check()

            return int(self.keys.get(keys[0]) == args[0])

        return compare_and_expire

    def close(self):
        pass


class FakeProcess:
    """A forward that runs until told it exited; its relay waits on it."""

    def __init__(self):
        self.stdout = []
        self.exit_code = None
        self._exited = threading.Event()

    def poll(self):
        return self.exit_code

    def wait(self, timeout=None):
        self._exited.wait(timeout)

        return self.exit_code


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def supervising(redis, epoch="e1", taken=None, starts=None):
    """Return a supervisor on ``redis`` as a join leaves it once started,
    without its thread."""
    clock = FakeClock()
    supervisor = JoinLinkSupervisor(
        name="pi",
        client_factory=lambda: redis,
        start_forward=lambda: starts.append(FakeProcess()) or starts[-1],
        lease_value=OURS,
        on_lease_taken=lambda value: taken.append(value),
        epoch=epoch,
        clock=clock,
        wall_clock=clock,
        lost_after_s=30,
    )
    supervisor.process = FakeProcess()
    supervisor.link.state = LINK_CONNECTED

    # Marks it supervising, as start() does, without running the loop.
    supervisor._thread = threading.Thread()

    return supervisor, clock


class RelinkRecorder(HasTraits):
    """Keeps every ``relinked`` value a link fires."""

    link = Instance(JoinLink)

    fired = List()

    @observe("link:relinked")
    def _record(self, event):
        self.fired.append(event.new)


def relinks(supervisor):
    """Return a recorder of ``supervisor``'s relinks; keep it referenced."""
    return RelinkRecorder(link=supervisor.link)


def test_backoff_grows_to_its_last_delay_and_resets():
    backoff = ReconnectBackoff(delays_s=[1, 2, 4])

    assert [backoff.next_delay() for _ in range(5)] == [1, 2, 4, 4, 4]

    backoff.reset()

    assert backoff.next_delay() == 1


def test_an_outage_warns_once(caplog):
    supervisor, _ = supervising(FakeRedis())

    with caplog.at_level(logging.INFO, logger=SUPERVISOR_LOGGER):
        supervisor.link_down("ssh: open failed")
        supervisor.link_down("dramatiq consumer: refused")

    assert supervisor.link.state == LINK_RECONNECTING
    assert supervisor.link.detail == "ssh: open failed"
    assert [record.levelno for record in caplog.records] == [logging.WARNING]


def test_a_blip_relinks_with_the_routes_kept(caplog):
    redis = FakeRedis({JOIN_LEASE_KEY: OURS, APP_EPOCH_KEY: "e1"})
    supervisor, clock = supervising(redis)
    recorder = relinks(supervisor)

    supervisor.link_down("ssh: open failed")
    clock.now += 5
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=SUPERVISOR_LOGGER):
        supervisor.run_once()

    assert supervisor.link.state == LINK_CONNECTED
    assert recorder.fired == [False]
    assert not supervisor.link.backlog_stale
    assert [record.levelno for record in caplog.records] == [logging.INFO]


def test_a_restarted_portable_relinks_with_the_routes_lost():
    redis = FakeRedis({APP_EPOCH_KEY: "e2"})
    supervisor, _ = supervising(redis)
    recorder = relinks(supervisor)

    supervisor.link_down("the ssh forward exited (255)")
    supervisor.run_once()

    assert supervisor.link.state == LINK_CONNECTED
    assert supervisor.epoch == "e2"
    assert redis.keys[JOIN_LEASE_KEY] == OURS
    assert recorder.fired == [True]


def test_a_lapsed_lease_is_claimed_again_with_the_routes_lost():
    redis = FakeRedis({APP_EPOCH_KEY: "e1"})
    supervisor, _ = supervising(redis)
    recorder = relinks(supervisor)

    supervisor.link_down("join lease renewal: refused")
    supervisor.run_once()

    assert redis.keys[JOIN_LEASE_KEY] == OURS
    assert recorder.fired == [True]


def test_a_portable_still_starting_is_waited_for():
    redis = FakeRedis({JOIN_LEASE_KEY: OURS})
    supervisor, _ = supervising(redis)
    recorder = relinks(supervisor)

    supervisor.link_down("ssh: open failed")
    supervisor.run_once()

    assert supervisor.link.state == LINK_RECONNECTING
    assert recorder.fired == []

    redis.keys[APP_EPOCH_KEY] = "e2"
    supervisor.run_once()

    assert supervisor.link.state == LINK_CONNECTED
    assert recorder.fired == [True]


def test_a_lease_another_computer_took_stops_the_supervisor():
    redis = FakeRedis({JOIN_LEASE_KEY: "theirs", APP_EPOCH_KEY: "e1"})
    taken = []
    supervisor, _ = supervising(redis, taken=taken)
    recorder = relinks(supervisor)

    supervisor.link_down("ssh: open failed")

    assert supervisor.run_once() is None
    assert supervisor.link.taken
    assert supervisor.link.state == LINK_LOST
    assert taken == ["theirs"]
    assert recorder.fired == []
    assert supervisor.run_once() is None


def test_a_long_outage_is_lost_and_keeps_retrying(caplog):
    redis = FakeRedis()
    supervisor, clock = supervising(redis)

    supervisor.link_down("ssh: open failed")
    redis.down = True
    delays = [supervisor.run_once()]
    clock.now += 31
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=SUPERVISOR_LOGGER):
        delays.append(supervisor.run_once())
        delays.append(supervisor.run_once())

    assert supervisor.link.state == LINK_LOST
    assert delays == [1, 2, 4]
    assert [record.levelno for record in caplog.records] == [logging.INFO]


def test_an_exited_forward_is_started_again_on_the_same_port():
    redis = FakeRedis({JOIN_LEASE_KEY: OURS, APP_EPOCH_KEY: "e1"})
    starts = []
    supervisor, _ = supervising(redis, starts=starts)
    supervisor.process.exit_code = 255

    supervisor.link_down("the ssh forward exited (255)")
    supervisor.run_once()

    assert len(starts) == 1
    assert supervisor.process is starts[0]
    assert supervisor.link.state == LINK_RECONNECTING

    supervisor.run_once()

    assert supervisor.link.state == LINK_CONNECTED


def test_a_restart_between_two_renewals_relinks():
    redis = FakeRedis({JOIN_LEASE_KEY: OURS, APP_EPOCH_KEY: "e2"})
    supervisor, _ = supervising(redis)
    recorder = relinks(supervisor)

    assert supervisor.run_once() == supervisor.renew_interval_s
    assert recorder.fired == [True]
    assert supervisor.epoch == "e2"


def test_a_failed_renewal_starts_an_outage():
    redis = FakeRedis({JOIN_LEASE_KEY: OURS, APP_EPOCH_KEY: "e1"})
    supervisor, _ = supervising(redis)
    redis.down = True

    supervisor.run_once()

    assert supervisor.link.state == LINK_RECONNECTING


def test_a_long_outage_leaves_a_stale_backlog():
    redis = FakeRedis({JOIN_LEASE_KEY: OURS, APP_EPOCH_KEY: "e1"})
    supervisor, clock = supervising(redis)
    recorder = relinks(supervisor)

    supervisor.link_down("ssh: open failed")
    clock.now += 11
    supervisor.run_once()

    assert recorder.fired == [False]
    assert supervisor.link.backlog_stale


def test_a_restarted_forward_leaves_a_stale_backlog():
    redis = FakeRedis({JOIN_LEASE_KEY: OURS, APP_EPOCH_KEY: "e1"})
    starts = []
    supervisor, _ = supervising(redis, starts=starts)
    supervisor.process.exit_code = 255

    supervisor.link_down("the ssh forward exited (255)")
    supervisor.run_once()
    supervisor.run_once()

    assert supervisor.link.state == LINK_CONNECTED
    assert supervisor.link.backlog_stale


def test_a_report_just_after_a_relink_is_a_straggler():
    redis = FakeRedis({JOIN_LEASE_KEY: OURS, APP_EPOCH_KEY: "e1"})
    supervisor, clock = supervising(redis)
    recorder = relinks(supervisor)

    supervisor.link_down("ssh: open failed")
    supervisor.run_once()
    clock.now += 1
    supervisor.link_down("dramatiq consumer: refused")

    assert supervisor.link.state == LINK_CONNECTED

    clock.now += 5
    supervisor.link_down("dramatiq consumer: refused")

    assert supervisor.link.state == LINK_RECONNECTING
    assert recorder.fired == [False]


class FailingRestore(HasTraits):
    """A router whose restore fails ``failures`` times, then succeeds."""

    link = Instance(JoinLink)

    failures = Int()

    fired = List()

    @observe("link:relinked")
    def _restore(self, event):
        self.fired.append((event.new, self.link.backlog_stale))

        if self.failures:
            self.failures -= 1
            self.link.restore_failed = "router: refused"

        else:
            self.link.resubscribed = True


def test_a_failed_restore_takes_the_link_down_until_restored():
    redis = FakeRedis({JOIN_LEASE_KEY: OURS, APP_EPOCH_KEY: "e1"})
    supervisor, _ = supervising(redis)
    router = FailingRestore(link=supervisor.link, failures=2)

    supervisor.link_down("ssh: open failed")
    delays = [supervisor.run_once(), supervisor.run_once()]

    assert supervisor.link.state == LINK_RECONNECTING
    assert supervisor.link.detail == "router: refused"
    assert delays == [1, 2]

    assert supervisor.run_once() == supervisor.renew_interval_s
    assert supervisor.link.state == LINK_CONNECTED
    assert router.fired == [(False, False), (True, True), (True, True)]


def test_a_failed_restore_is_not_debounced(caplog):
    redis = FakeRedis({JOIN_LEASE_KEY: OURS, APP_EPOCH_KEY: "e2"})
    supervisor, _ = supervising(redis)
    router = FailingRestore(link=supervisor.link, failures=1)

    with caplog.at_level(logging.WARNING, logger=SUPERVISOR_LOGGER):
        supervisor.run_once()

    assert supervisor.link.state == LINK_RECONNECTING
    assert router.fired == [(True, True)]
    assert len(caplog.records) == 1
