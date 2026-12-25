# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The monitor reports the search as ended once the device is connected."""

# Standard library imports.
import json

# Third-party imports.
import pytest

# Enthought library imports.
from traits.api import Any, Bool, Str

# Microdrop package imports.
import peripheral_device_controller_base.services.peripheral_device_monitor_mixin_service as monitor_module  # noqa: E501

# Microdrop utils imports.
from microdrop_utils.datetime_helpers import TimestampedMessage

CONNECTED = "Fake/signals/connected"
SEARCHING = "Fake/signals/searching"


class FakeMonitor(monitor_module.PeripheralDeviceMonitorMixinService):
    """The mixin with the traits the composed controller gives it."""

    _device_name = Str("Fake")
    connected_topic = Str(CONNECTED)
    searching_topic = Str(SEARCHING)
    connection_active = Bool(False)
    proxy = Any()

    def _make_proxy(self, port_name):
        return object()


@pytest.fixture
def published(monkeypatch):
    """The (topic, message) pairs the monitor publishes."""
    sent = []

    monkeypatch.setattr(
        monitor_module,
        "publish_message",
        lambda message, topic: sent.append((topic, message)),
    )

    return sent


def test_connecting_ends_the_search(published):
    monitor = FakeMonitor()

    monitor._connect_to_device("COM7")

    assert monitor.connection_active
    assert published == [(SEARCHING, json.dumps(False))]


def test_connected_signal_ends_the_search_when_already_marked_active(published):
    # The listener marks the connection active before it calls the handler.
    monitor = FakeMonitor(connection_active=True)

    monitor.on_connected_signal("COM7")

    assert published == [(SEARCHING, json.dumps(False))]


def test_start_request_while_connected_reports_no_search(published):
    monitor = FakeMonitor(connection_active=True)

    monitor.on_start_device_monitoring_request(TimestampedMessage("", 0))

    assert published == [
        (CONNECTED, "Fake_connected"),
        (SEARCHING, json.dumps(False)),
    ]
