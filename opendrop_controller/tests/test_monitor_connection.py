# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The OpenDrop counts as connected only once its board has answered, and every
disconnect turns realtime mode off (#1386). No Redis, no hardware."""

# Standard library imports.
from types import SimpleNamespace

# Third-party imports.
import numpy as np
import pytest
from apscheduler.schedulers.background import BackgroundScheduler

# Enthought library imports.
from traits.api import Any

# Microdrop package imports.
from dropbot_controller.consts import REALTIME_MODE_KEY
from opendrop_controller import opendrop_controller_base
from opendrop_controller.consts import (
    BOARD_BOOT_TIMEOUT_S,
    OPENDROP_CONNECTED,
    OPENDROP_DISCONNECTED,
    REALTIME_MODE_UPDATED,
)
from opendrop_controller.opendrop_controller_base import OpenDropControllerBase
from opendrop_controller.services import opendrop_monitor_mixin_service
from opendrop_controller.services.opendrop_monitor_mixin_service import (
    OpenDropMonitorMixinService,
)

# Microdrop utils imports.
from microdrop_utils import realtime_mode_mixin
from microdrop_utils.datetime_helpers import TimestampedMessage

STATE_TOPICS = (OPENDROP_CONNECTED, OPENDROP_DISCONNECTED, REALTIME_MODE_UPDATED)


class _Clock:
    """Time that passes only while sleeping or waiting for a reply."""

    now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class _Board:
    """Hands out proxies to a board that answers from its ``answers_from``-th
    write on one port opening."""

    def __init__(self):
        self.answers_from = 1
        self.write_error = None
        self.on_write = None
        self.clock = _Clock()
        self.proxies = []

    def open(self, **kwargs):
        self.proxies.append(_Proxy(self))

        return self.proxies[-1]


class _Proxy:
    def __init__(self, board):
        self.board = board
        self.state_of_channels = np.zeros(1, dtype=bool)
        self.writes = 0
        self.is_open = False

    def connect(self):
        self.is_open = True

    def close(self):
        self.is_open = False

    def check_connection(self):
        return self.is_open

    def write_state(self, read_timeout_ms, **kwargs):
        if self.board.write_error is not None:
            raise self.board.write_error

        self.writes += 1

        if self.board.on_write is not None:
            self.board.on_write()

        answered = self.writes >= self.board.answers_from

        if not answered:
            self.board.clock.sleep(read_timeout_ms / 1000)

        return {"connected": answered}


class _Controller(OpenDropMonitorMixinService, OpenDropControllerBase):
    proxy = Any()
    preferences = Any(
        SimpleNamespace(
            port_hint="fake", baud_rate=1, serial_timeout_s=0, read_timeout_ms=1
        )
    )

    def traits_init(self):
        """Register no listener actor."""


@pytest.fixture
def published(monkeypatch):
    """The connection and realtime mode ``(topic, payload)`` pairs, in order."""
    messages = []

    def publish_message(message, topic):
        if topic in STATE_TOPICS:
            messages.append((topic, message))

    monkeypatch.setattr(opendrop_controller_base, "publish_message", publish_message)

    return messages


@pytest.fixture
def key_store(monkeypatch):
    store = {}
    monkeypatch.setattr(realtime_mode_mixin, "app_globals", store)

    return store


@pytest.fixture
def board(monkeypatch, key_store):
    fake = _Board()
    monkeypatch.setattr(
        opendrop_monitor_mixin_service, "OpenDropSerialProxy", fake.open
    )
    monkeypatch.setattr(opendrop_monitor_mixin_service, "time", fake.clock)

    return fake


def _monitor_tick(controller):
    ports = controller._monitor_connection()
    controller._on_port_discovered(SimpleNamespace(retval=ports))


def test_a_silent_board_is_never_connected_and_is_retried_quietly(
    monkeypatch, published, board
):
    warnings = []
    monkeypatch.setattr(
        opendrop_monitor_mixin_service.logger, "warning", warnings.append
    )
    board.answers_from = float("inf")
    controller = _Controller()

    _monitor_tick(controller)
    _monitor_tick(controller)

    assert len(board.proxies) == 2
    assert not any(proxy.is_open for proxy in board.proxies)
    assert controller.proxy is None
    assert not controller.opendrop_connection_active
    assert published == []
    assert len(warnings) == 1

    board.answers_from = 1
    _monitor_tick(controller)

    assert controller.proxy is board.proxies[-1]
    assert published == [(OPENDROP_CONNECTED, "True")]


def test_a_board_slow_to_boot_connects_on_the_same_port_opening(published, board):
    board.answers_from = 4
    controller = _Controller()

    _monitor_tick(controller)

    assert len(board.proxies) == 1
    assert controller.opendrop_connection_active
    assert published == [(OPENDROP_CONNECTED, "True")]


def test_a_long_read_timeout_does_not_extend_the_boot_deadline(board):
    board.answers_from = float("inf")
    controller = _Controller()
    controller.preferences = SimpleNamespace(
        port_hint="fake", baud_rate=1, serial_timeout_s=0, read_timeout_ms=4000
    )

    _monitor_tick(controller)

    assert board.clock.now == BOARD_BOOT_TIMEOUT_S


@pytest.mark.parametrize("answers_from", [1, float("inf")])
def test_stopping_during_an_attempt_abandons_it(published, board, answers_from):
    board.answers_from = answers_from
    controller = _Controller()
    board.on_write = controller.cleanup

    _monitor_tick(controller)
    _monitor_tick(controller)

    assert [proxy.writes for proxy in board.proxies] == [1]
    assert not board.proxies[0].is_open
    assert controller.proxy is None
    assert not controller.opendrop_connection_active
    assert published == []


def test_stopping_ends_the_monitor_for_good(published, board):
    scheduler = BackgroundScheduler()
    scheduler.start()
    controller = _Controller(monitor_scheduler=scheduler)

    controller.cleanup()
    controller.on_retry_connection_request("")
    controller.on_disconnected_signal("")

    assert not scheduler.running
    assert controller.monitor_scheduler is scheduler


def test_no_second_attempt_starts_while_one_runs(published, board):
    controller = _Controller(_connecting=True)

    _monitor_tick(controller)

    assert board.proxies == []


def _echo(controller, topic):
    """Deliver a signal the backend published itself."""
    controller.listener_actor_routine(TimestampedMessage("True", 1.0), topic)


def test_a_late_connected_signal_does_not_revive_a_lost_connection(board):
    controller = _Controller()

    _echo(controller, OPENDROP_CONNECTED)

    assert not controller.opendrop_connection_active


def test_a_late_disconnected_signal_leaves_the_new_connection_alone(published, board):
    controller = _Controller()
    _monitor_tick(controller)
    _lose_the_port(controller, board)
    _monitor_tick(controller)
    controller.realtime_mode = True
    published.clear()

    _echo(controller, OPENDROP_DISCONNECTED)

    assert controller.proxy is board.proxies[-1]
    assert controller.proxy.is_open
    assert controller.opendrop_connection_active
    assert controller.realtime_mode
    assert published == []


def _lose_the_port(controller, board):
    controller.proxy.close()
    controller._monitor_connection()


def _fail_a_write(controller, board):
    board.write_error = OSError("unplugged")
    controller._push_state_to_device(force=True)


def _miss_a_reply(controller, board):
    board.answers_from = float("inf")
    controller._push_state_to_device(force=True)


@pytest.mark.parametrize("lose", [_lose_the_port, _fail_a_write, _miss_a_reply])
def test_a_disconnect_is_published_once_and_turns_realtime_off(
    published, key_store, board, lose
):
    controller = _Controller()
    _monitor_tick(controller)
    controller.realtime_mode = True
    published.clear()

    lose(controller, board)

    assert controller.proxy is None
    assert not controller.opendrop_connection_active
    assert not controller.realtime_mode
    assert key_store[REALTIME_MODE_KEY] is False
    assert published == [
        (REALTIME_MODE_UPDATED, "False"),
        (OPENDROP_DISCONNECTED, "True"),
    ]
