# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Droplet detection turns the high voltage on itself. With realtime mode off it
must not energise the channels an earlier selection left latched in the
firmware; with realtime mode on it must leave the actuation alone. It never
reports success unless the board confirms the high voltage state it was left in
(#1391). No Redis."""

# Standard library imports.
import json
import threading
from types import SimpleNamespace

# Third-party imports.
import numpy as np
import pytest

# Enthought library imports.
from traits.api import Any

# Microdrop package imports.
from device_viewer.consts import user_disabled_channels_mirror
from dropbot_controller.consts import (
    DROPLETS_DETECTED,
    REALTIME_MODE_KEY,
    REALTIME_MODE_UPDATED,
)
from dropbot_controller.services import droplet_detection_mixin_service
from dropbot_controller.services.droplet_detection_mixin_service import (
    DropletDetectionMixinService,
)

# Microdrop utils imports.
from microdrop_utils.realtime_mode_mixin import RealtimeModeMixin

#: The channel holding liquid on the fake board.
LIQUID_CHANNEL = 3


class _Board:
    """A DropBot whose channels stay latched while its output is off, and whose
    state, like the driver's, does not include the channels."""

    number_of_channels = 8

    def __init__(self, latched, output_on):
        self.transaction_lock = threading.RLock()
        self.disabled_channels_mask = np.zeros(self.number_of_channels, dtype=int)
        self.latched = set(latched)
        self.clear_fails = False
        self.scan_fails = False
        self.restore_fails = False
        self.switch_off_fails = False

        #: The state reads, counted from 1, whose reply cannot be parsed.
        self.unreadable_reads = set()
        self.state_reads = 0

        #: Called during each scan.
        self.on_scan = lambda: None
        self._state = {
            "voltage": 100,
            "frequency": 10_000,
            "hv_output_enabled": output_on,
            "hv_output_selected": output_on,
        }

        #: Whether the output was ever on, and the latched channels it drove.
        self.output_was_on = output_on
        self.energised = set()

    @property
    def state(self):
        self.state_reads += 1

        return {} if self.state_reads in self.unreadable_reads else dict(self._state)

    @state.setter
    def state(self, value):
        if self.restore_fails:
            raise OSError("Did not receive response.")

        self.update_state(**value)

    @property
    def voltage(self):
        return self._state["voltage"]

    @property
    def frequency(self):
        return self._state["frequency"]

    @property
    def output_is_on(self):
        return self._state["hv_output_enabled"]

    def update_state(self, **changes):
        if self.switch_off_fails and changes.get("hv_output_enabled") is False:
            raise OSError("Did not receive response.")

        self._state.update(changes)

        if self._state["hv_output_enabled"]:
            self.output_was_on = True
            self.energised |= self.latched

    def turn_off_all_channels(self):
        if self.clear_fails:
            raise OSError("Did not receive response.")

        self.latched = set()

    def channel_capacitances(self, channels):
        """Like the firmware, leaves the latched channels as it found them."""
        self.on_scan()

        if self.scan_fails:
            raise OSError("Did not receive response.")

        return [50e-12 if channel == LIQUID_CHANNEL else 1e-12 for channel in channels]


class _Backend(DropletDetectionMixinService, RealtimeModeMixin):
    proxy = Any()
    preferences = Any(SimpleNamespace(droplet_detection_capacitance=10))


@pytest.fixture
def realtime_updates():
    """The REALTIME_MODE_UPDATED payloads, in order."""
    return []


@pytest.fixture
def replies(monkeypatch, realtime_updates):
    """The DROPLETS_DETECTED replies, in order."""
    messages = []

    def publish_message(topic, message):
        if topic == REALTIME_MODE_UPDATED:
            realtime_updates.append(message)
            return

        assert topic == DROPLETS_DETECTED
        messages.append(json.loads(message))

    monkeypatch.setattr(
        droplet_detection_mixin_service, "publish_message", publish_message
    )
    monkeypatch.setattr(
        droplet_detection_mixin_service, "time", SimpleNamespace(sleep=lambda _: None)
    )
    monkeypatch.setattr(user_disabled_channels_mirror, "read", lambda: set())

    return messages


def test_latched_channels_are_not_energised_with_realtime_off(replies):
    board = _Board(latched={1, 2}, output_on=False)
    original_state = board.state

    _Backend(proxy=board).on_detect_droplets_request("[1, 3]")

    assert board.output_was_on
    assert board.energised == set()
    assert board.latched == set()
    assert board.state == original_state
    assert replies == [
        {"success": True, "detected_channels": [LIQUID_CHANNEL], "error": ""}
    ]


def test_a_failed_clear_keeps_the_output_off_and_replies_with_a_failure(replies):
    board = _Board(latched={1, 2}, output_on=False)
    board.clear_fails = True

    _Backend(proxy=board).on_detect_droplets_request("[1, 3]")

    assert not board.output_was_on
    assert len(replies) == 1
    assert replies[0]["success"] is False
    assert replies[0]["detected_channels"] == []
    assert "Did not receive response." in replies[0]["error"]


def test_a_failed_scan_turns_the_output_back_off(replies):
    board = _Board(latched={1, 2}, output_on=False)
    board.scan_fails = True
    original_state = board.state

    _Backend(proxy=board).on_detect_droplets_request("[1, 3]")

    assert board.energised == set()
    assert board.state == original_state
    assert [reply["success"] for reply in replies] == [False]


def test_the_actuation_is_kept_with_realtime_on(replies):
    board = _Board(latched={1, 2}, output_on=True)
    board.clear_fails = True
    original_state = board.state

    _Backend(proxy=board, realtime_mode=True).on_detect_droplets_request("[1, 3]")

    assert board.latched == {1, 2}
    assert board.state == original_state
    assert replies == [
        {"success": True, "detected_channels": [LIQUID_CHANNEL], "error": ""}
    ]


def test_an_output_the_board_switched_off_is_not_switched_on_again(
    replies, realtime_updates, realtime_mode_key_store
):
    board = _Board(latched={1, 2}, output_on=False)
    backend = _Backend(proxy=board, realtime_mode=True)

    backend.on_detect_droplets_request("[1, 3]")

    assert not board.output_was_on
    assert not backend.realtime_mode
    assert realtime_mode_key_store == {REALTIME_MODE_KEY: False}
    assert realtime_updates == ["False"]
    assert [reply["success"] for reply in replies] == [False]
    assert "switched its high voltage off" in replies[0]["error"]


@pytest.mark.parametrize("realtime_mode", [False, True])
def test_an_unreadable_state_refuses_the_detection(replies, realtime_mode):
    board = _Board(latched={1, 2}, output_on=realtime_mode)
    board.unreadable_reads = {1}
    backend = _Backend(proxy=board, realtime_mode=realtime_mode)

    backend.on_detect_droplets_request("[1, 3]")

    assert board.output_was_on == realtime_mode
    assert board.latched == {1, 2}
    assert [reply["success"] for reply in replies] == [False]


@pytest.mark.parametrize("realtime_mode", [False, True])
def test_a_failed_restore_switches_the_output_off(
    replies, realtime_updates, realtime_mode_key_store, realtime_mode
):
    board = _Board(latched={1, 2}, output_on=realtime_mode)
    board.restore_fails = True
    backend = _Backend(proxy=board, realtime_mode=realtime_mode)

    backend.on_detect_droplets_request("[1, 3]")

    assert not board.output_is_on
    assert not backend.realtime_mode
    assert not realtime_mode_key_store.get(REALTIME_MODE_KEY)
    assert realtime_updates == (["False"] if realtime_mode else [])
    assert [reply["success"] for reply in replies] == [False]
    assert "was switched off" in replies[0]["error"]


def test_a_failed_switch_off_is_reported(replies):
    board = _Board(latched=set(), output_on=False)
    board.restore_fails = True
    board.switch_off_fails = True

    _Backend(proxy=board).on_detect_droplets_request("[1, 3]")

    assert [reply["success"] for reply in replies] == [False]
    assert "may still be on" in replies[0]["error"]


def test_realtime_turned_off_during_the_scan_leaves_the_output_off(replies):
    board = _Board(latched={1, 2}, output_on=True)
    backend = _Backend(proxy=board, realtime_mode=True)
    board.on_scan = lambda: backend.trait_set(realtime_mode=False)

    backend.on_detect_droplets_request("[1, 3]")

    assert not board.output_is_on
    assert [reply["success"] for reply in replies] == [True]


def test_a_halt_during_the_scan_keeps_the_output_off(replies, realtime_updates):
    board = _Board(latched={1, 2}, output_on=True)
    backend = _Backend(proxy=board, realtime_mode=True)

    def halt():
        board.update_state(hv_output_enabled=False)
        board.energised = set()

    board.on_scan = halt

    backend.on_detect_droplets_request("[1, 3]")

    assert not board.output_is_on
    assert board.energised == set()
    assert board.frequency == 10_000
    assert not backend.realtime_mode
    assert realtime_updates == ["False"]
    assert [reply["success"] for reply in replies] == [False]


def test_the_output_is_never_written_on_under_realtime_mode(replies, monkeypatch):
    board = _Board(latched={1, 2}, output_on=True)
    written = []
    update_state = board.update_state

    def record(**changes):
        written.append(changes)
        update_state(**changes)

    monkeypatch.setattr(board, "update_state", record)

    _Backend(proxy=board, realtime_mode=True).on_detect_droplets_request("[1, 3]")

    assert written
    assert not any("hv_output_enabled" in changes for changes in written)
    assert [reply["success"] for reply in replies] == [True]


def test_an_unconfirmed_restore_is_not_a_success(replies):
    board = _Board(latched=set(), output_on=False)

    def lose_every_later_read():
        board.unreadable_reads = set(range(board.state_reads + 1, 100))

    board.on_scan = lose_every_later_read

    _Backend(proxy=board).on_detect_droplets_request("[1, 3]")

    assert not board.output_is_on
    assert [reply["success"] for reply in replies] == [False]


def test_one_garbled_read_back_does_not_stop_a_protocol(replies, realtime_updates):
    board = _Board(latched={1, 2}, output_on=True)
    backend = _Backend(proxy=board, realtime_mode=True)

    def garble_the_next_read():
        board.unreadable_reads = {board.state_reads + 1}

    board.on_scan = garble_the_next_read

    backend.on_detect_droplets_request("[1, 3]")

    assert board.output_is_on
    assert backend.realtime_mode
    assert realtime_updates == []
    assert [reply["success"] for reply in replies] == [True]
