# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Turning realtime mode on must not energise channels an earlier selection left
latched in the firmware (#1363). Runs the real realtime and electrode request
handlers against a fake board. No Redis."""

# Standard library imports.
import json
import threading

# Third-party imports.
import numpy as np
import pytest

# Enthought library imports.
from traits.api import Any

# Microdrop package imports.
from dropbot_controller.consts import REALTIME_MODE_UPDATED
from dropbot_controller.services import dropbot_states_setting_mixin_service
from dropbot_controller.services.dropbot_states_setting_mixin_service import (
    DropbotStatesSettingMixinService,
)
from electrode_controller.consts import LAST_CHANNELS_REQUESTED_KEY
from electrode_controller.services import electrode_state_change_service
from electrode_controller.services.electrode_state_change_service import (
    ElectrodeStateChangeMixinService,
)

# Microdrop utils imports.
from microdrop_utils import realtime_mode_mixin


class _Board:
    """A DropBot whose channels stay latched while its output is off."""

    number_of_channels = 8

    def __init__(self, latched=()):
        self.transaction_lock = threading.RLock()
        self.latched = set(latched)
        self.output_on = False
        self.clear_fails = False
        self.calls = []

        #: Every set of channels that carried high voltage, in order.
        self.energised = []

    @property
    def state_of_channels(self):
        states = np.zeros(self.number_of_channels, dtype=int)
        states[sorted(self.latched)] = 1

        return states

    def turn_off_all_channels(self):
        self.calls.append("clear")

        if self.clear_fails:
            raise OSError("Did not receive response.")

        self.apply(set())

    def update_state(self, **state):
        self.calls.append(state)
        self.output_on = state["hv_output_enabled"]
        self.apply(self.latched)

    def apply(self, channels):
        self.latched = set(channels)

        if self.output_on and self.latched:
            self.energised.append(set(self.latched))


class _Backend(DropbotStatesSettingMixinService, ElectrodeStateChangeMixinService):
    proxy = Any()


@pytest.fixture
def globals_store(monkeypatch):
    store = {}

    for service in (
        realtime_mode_mixin,
        dropbot_states_setting_mixin_service,
        electrode_state_change_service,
    ):
        monkeypatch.setattr(service, "app_globals", store)

    return store


@pytest.fixture
def published(monkeypatch, globals_store):
    """The realtime signals published, with the electrode path kept off Redis."""
    messages = []

    def actuate(board, channels, **_options):
        board.apply(channels)

        return list(channels)

    class _NoDisabledChannels:
        @staticmethod
        def drop_from(channels, _context):
            return sorted(channels)

    monkeypatch.setattr(
        dropbot_states_setting_mixin_service,
        "publish_message",
        lambda topic, message: messages.append((topic, message)),
    )
    monkeypatch.setattr(
        electrode_state_change_service, "publish_message", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(electrode_state_change_service, "actuate_channels", actuate)
    monkeypatch.setattr(
        electrode_state_change_service,
        "user_disabled_channels_mirror",
        _NoDisabledChannels,
    )

    return messages


def _request(channels):
    return json.dumps({"channels": channels})


def test_latched_channels_are_cleared_before_the_output_is_enabled(
    published, globals_store
):
    board = _Board(latched={1, 2})
    globals_store[LAST_CHANNELS_REQUESTED_KEY] = _request([1, 2])
    backend = _Backend(proxy=board)

    backend.on_set_realtime_mode_request("True")

    assert board.calls == [
        "clear",
        {"hv_output_selected": True, "hv_output_enabled": True},
    ]
    assert board.energised == []
    assert published == [(REALTIME_MODE_UPDATED, "True")]

    # A halt replays this request; it must not bring the old channels back.
    assert json.loads(globals_store[LAST_CHANNELS_REQUESTED_KEY]) == {"channels": []}


def test_a_failed_clear_leaves_the_output_off(published):
    board = _Board(latched={1, 2})
    board.clear_fails = True
    backend = _Backend(proxy=board)

    backend.on_set_realtime_mode_request("True")

    assert board.calls == ["clear"]
    assert board.output_on is False
    assert backend.realtime_mode is False
    assert published == [(REALTIME_MODE_UPDATED, "False")]


def test_only_the_selection_sent_after_the_signal_is_energised(published):
    board = _Board()
    backend = _Backend(proxy=board)

    backend.on_set_realtime_mode_request("True")
    backend.on_electrodes_state_change_request(_request([1, 2]))
    backend.on_set_realtime_mode_request("False")
    board.energised.clear()

    # Changed on screen meanwhile: 1 cleared, 3 added.
    backend.on_set_realtime_mode_request("True")
    backend.on_electrodes_state_change_request(_request([2, 3]))

    assert board.energised == [{2, 3}]


def test_an_echoed_request_keeps_the_applied_channels(published):
    """Status panes publish the mode back once REALTIME_MODE_UPDATED moves their
    toggle; that late request must not wipe a selection or a protocol step."""
    board = _Board()
    backend = _Backend(proxy=board)
    backend.on_set_realtime_mode_request("True")
    backend.on_electrodes_state_change_request(_request([4]))

    backend.on_set_realtime_mode_request("True")

    assert board.latched == {4}
    assert board.calls.count("clear") == 1
