# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!
"""ELECTRODES_STATE_APPLIED goes out only for an electrode state the OpenDrop
has answered (#1366). The real serial proxy over a fake port; no Redis, no
hardware."""

# Standard library imports.
import json
from threading import Thread

# Third-party imports.
import pytest

# Enthought library imports.
from traits.api import Any

# Microdrop package imports.
from device_viewer.consts import user_disabled_channels_mirror
from electrode_controller.consts import (
    ELECTRODES_STATE_APPLIED,
    ELECTRODES_STATE_CHANGE,
)
from opendrop_controller import opendrop_controller_base
from opendrop_controller.consts import (
    NUM_CONTROL_IN_BYTES,
    NUM_ELECTRODE_BYTES,
    SET_FEEDBACK,
)
from opendrop_controller.opendrop_controller_base import OpenDropControllerBase
from opendrop_controller.opendrop_serial_proxy import OpenDropSerialProxy
from opendrop_controller.services import (
    opendrop_electrodes_mixin_service as electrodes_service,
)
from opendrop_controller.services.opendrop_states_setting_mixin_service import (
    OpenDropStatesSettingMixinService,
)

# Microdrop utils imports.
from microdrop_utils import realtime_mode_mixin
from microdrop_utils.datetime_helpers import TimestampedMessage


class _Preferences:
    read_timeout_ms = 5


class _SerialPort:
    """Records the electrode frames and answers each read with ``reply``."""

    is_open = True

    def __init__(self):
        self.electrode_frames = []
        self.reply = bytes(NUM_CONTROL_IN_BYTES)
        self.write_error = None

    def reset_input_buffer(self):
        pass

    def write(self, data):
        if self.write_error is not None:
            raise self.write_error

        if len(data) == NUM_ELECTRODE_BYTES:
            self.electrode_frames.append(bytes(data))

    def flush(self):
        pass

    def read(self, size):
        return self.reply[:size]

    def close(self):
        self.is_open = False


class _Controller(
    electrodes_service.OpenDropElectrodesMixinService,
    OpenDropStatesSettingMixinService,
    OpenDropControllerBase,
):
    preferences = Any()

    def traits_init(self):
        """Register no listener actor."""


@pytest.fixture
def acks(monkeypatch):
    """The ack payloads published, in order."""
    published = []

    def record(message="", topic=""):
        if topic == ELECTRODES_STATE_APPLIED:
            published.append(message)

    monkeypatch.setattr(electrodes_service, "publish_message", record)
    monkeypatch.setattr(opendrop_controller_base, "publish_message", record)
    monkeypatch.setattr(electrodes_service, "app_globals", {})
    monkeypatch.setattr(realtime_mode_mixin, "app_globals", {})
    monkeypatch.setattr(user_disabled_channels_mirror, "read", lambda: {3})

    return published


def _controller(realtime_mode=True):
    proxy = OpenDropSerialProxy(port="fake", baud_rate=1, serial_timeout_s=0)
    proxy.serial_port = _SerialPort()

    controller = _Controller(proxy=proxy, preferences=_Preferences())
    controller.realtime_mode = realtime_mode

    return controller, proxy.serial_port


def _request(controller, channels):
    controller.on_electrodes_state_change_request(
        TimestampedMessage(json.dumps({"channels": channels}), None)
    )


def _deliver(controller, topic, payload, timestamp):
    """Hand a message to the listener, as the message router does."""
    controller.opendrop_connection_active = True
    controller.listener_actor_routine(TimestampedMessage(payload, timestamp), topic)


def test_an_answered_write_acks_the_channels_switched_on(acks):
    controller, port = _controller()

    _request(controller, [1, 2, 3])

    # Channel 3 is user-disabled, so it is neither driven nor counted.
    assert port.electrode_frames == [bytes([0b110]) + bytes(NUM_ELECTRODE_BYTES - 1)]
    assert acks == ["2"]


def test_back_to_back_changes_are_each_written_before_their_ack(acks):
    controller, port = _controller()

    _request(controller, [0])
    _request(controller, [1])

    assert [frame[0] for frame in port.electrode_frames] == [0b01, 0b10]
    assert acks == ["1", "1"]


def test_a_clear_is_written_and_acked_while_a_newer_request_waits(acks):
    controller, port = _controller()
    newer = TimestampedMessage(json.dumps({"channels": [1]}), 2.0)
    controller.timestamps[ELECTRODES_STATE_CHANGE] = newer.timestamp_dt

    _deliver(controller, ELECTRODES_STATE_CHANGE, '{"channels": []}', 1.0)
    _deliver(controller, ELECTRODES_STATE_CHANGE, newer, 2.0)

    assert [frame[0] for frame in port.electrode_frames] == [0, 0b10]
    assert acks == ["0", "1"]


def test_a_clear_overtaken_by_an_invalid_request_is_written_and_acked(acks):
    controller, port = _controller()

    _deliver(controller, ELECTRODES_STATE_CHANGE, "not a request", 2.0)
    _deliver(controller, ELECTRODES_STATE_CHANGE, '{"channels": []}', 1.0)

    assert port.electrode_frames == [bytes(NUM_ELECTRODE_BYTES)]
    assert acks == ["0"]


def test_an_older_setting_does_not_undo_a_newer_one(acks):
    controller, _port = _controller()

    _deliver(controller, SET_FEEDBACK, "True", 2.0)
    _deliver(controller, SET_FEEDBACK, "False", 1.0)

    assert controller.feedback_enabled


def test_a_request_overtaken_by_a_newer_one_is_not_written(acks):
    controller, port = _controller()
    older = TimestampedMessage(json.dumps({"channels": [0]}), 1.0)
    newer = TimestampedMessage(json.dumps({"channels": [1]}), 2.0)

    controller.on_electrodes_state_change_request(newer)
    controller.on_electrodes_state_change_request(older)

    assert [frame[0] for frame in port.electrode_frames] == [0b10]
    assert acks == ["1"]


def test_an_unchanged_state_is_acked(acks):
    controller, _port = _controller()

    _request(controller, [0])
    _request(controller, [0])

    assert acks == ["1", "1"]


def test_an_unanswered_write_is_not_acked(acks):
    controller, port = _controller()
    port.reply = b""

    _request(controller, [0])

    assert len(port.electrode_frames) == 1
    assert acks == []


def test_a_failed_write_is_not_acked(acks):
    controller, port = _controller()
    port.write_error = OSError("unplugged")

    _request(controller, [0])

    assert acks == []


def test_realtime_off_neither_writes_nor_acks_an_actuation(acks):
    controller, port = _controller(realtime_mode=False)

    _request(controller, [0])

    assert port.electrode_frames == []
    assert acks == []


def test_a_setting_written_with_realtime_off_switches_no_channel_on(acks):
    controller, port = _controller(realtime_mode=False)
    _request(controller, [0])

    controller.on_set_feedback_request("True")

    assert port.electrode_frames == [bytes(NUM_ELECTRODE_BYTES)]


def test_realtime_on_drives_the_remembered_channels(acks):
    controller, port = _controller(realtime_mode=False)
    _request(controller, [0])

    controller.on_set_realtime_mode_request("True")

    assert [frame[0] for frame in port.electrode_frames] == [0b01]
    assert controller.realtime_mode


def test_realtime_on_leaves_out_a_channel_disabled_since(acks, monkeypatch):
    controller, port = _controller(realtime_mode=False)
    _request(controller, [0, 1])
    monkeypatch.setattr(user_disabled_channels_mirror, "read", lambda: {0})

    controller.on_set_realtime_mode_request("True")
    controller.on_set_feedback_request("True")

    assert [frame[0] for frame in port.electrode_frames] == [0b10, 0b10]


def test_a_failed_realtime_on_leaves_no_channel_to_write(acks):
    controller, _port = _controller(realtime_mode=False)
    proxy = controller.proxy
    _request(controller, [0])

    def fail(**kwargs):
        raise RuntimeError("write failed")

    proxy.write_state = fail

    with pytest.raises(RuntimeError):
        controller.on_set_realtime_mode_request("True")

    assert not controller.realtime_mode
    assert not proxy.state_of_channels.any()


def test_realtime_off_forgets_the_channels(acks):
    controller, port = _controller()
    _request(controller, [0])

    controller.on_set_realtime_mode_request("False")
    controller.on_set_realtime_mode_request("True")

    assert [frame[0] for frame in port.electrode_frames][:2] == [0b01, 0]
    assert not controller.proxy.state_of_channels.any()


def test_realtime_off_still_applies_and_acks_a_clear_all(acks):
    controller, port = _controller(realtime_mode=False)

    _request(controller, [])

    assert port.electrode_frames == [bytes(NUM_ELECTRODE_BYTES)]
    assert acks == ["0"]


def test_a_connection_check_leaves_a_write_in_progress_alone():
    controller, port = _controller()
    proxy = controller.proxy
    results = []
    port.reset_input_buffer = lambda: results.append("touched")

    with proxy.transaction_lock:
        checker = Thread(target=lambda: results.append(proxy.check_connection()))
        checker.start()
        checker.join(timeout=5)

    assert results == [True]
