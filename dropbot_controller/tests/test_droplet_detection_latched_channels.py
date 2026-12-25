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
firmware; with realtime mode on it must leave the actuation alone. No Redis."""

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
from dropbot_controller.consts import DROPLETS_DETECTED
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
        return dict(self._state)

    @state.setter
    def state(self, value):
        self.update_state(**value)

    @property
    def voltage(self):
        return self._state["voltage"]

    @property
    def frequency(self):
        return self._state["frequency"]

    def update_state(self, **changes):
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
        if self.scan_fails:
            raise OSError("Did not receive response.")

        return [50e-12 if channel == LIQUID_CHANNEL else 1e-12 for channel in channels]


class _Backend(DropletDetectionMixinService, RealtimeModeMixin):
    proxy = Any()
    preferences = Any(SimpleNamespace(droplet_detection_capacitance=10))


@pytest.fixture
def replies(monkeypatch):
    """The DROPLETS_DETECTED replies, in order."""
    messages = []

    def publish_message(topic, message):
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
