# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A joined frontend resyncing while the DropBot is disconnected is told so
by a re-announce of the disconnected signal, which the backend's own listener
ignores: it must not tear down a connection that completed meanwhile.
Hardware-free, no Redis."""

# Enthought library imports.
from traits.api import Bool, Dict, HasTraits, Int, List

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    DISCONNECTED_REANNOUNCE,
    PORTABLE_DROPBOT_DISCONNECTED,
    START_DEVICE_MONITORING,
)
from portable_dropbot_controller.port_lease_guard import PortLeaseGuard
from portable_dropbot_controller.portable_dropbot_controller_base import (
    PortableDropbotControllerBase,
)
from portable_dropbot_controller.services import (
    portable_dropbot_monitor_mixin_service as mod,
)

# Microdrop utils imports.
from microdrop_utils.datetime_helpers import TimestampedMessage


class _Listener(HasTraits):
    """Stands in for the composed controller: just what the listener reads."""

    portable_dropbot_connection_active = Bool(True)
    timestamps = Dict()
    disconnects = List()

    def on_disconnected_signal(self, message):
        self.disconnects.append(str(message))


def _dispatch(listener, content):
    message = TimestampedMessage(content, 1000.0)
    PortableDropbotControllerBase.listener_actor_routine(
        listener, message, PORTABLE_DROPBOT_DISCONNECTED
    )


def test_backend_ignores_a_disconnected_reannounce():
    listener = _Listener()

    _dispatch(listener, DISCONNECTED_REANNOUNCE)

    assert listener.disconnects == []
    assert listener.portable_dropbot_connection_active is True


def test_backend_still_handles_a_real_disconnect():
    listener = _Listener()

    _dispatch(listener, "True")

    assert listener.disconnects == ["True"]
    assert listener.portable_dropbot_connection_active is False


class _Base(HasTraits):
    refused = List()
    reannounced = Int()

    def _on_request_refused(self, topic, message, reason):
        self.refused.append(topic)

    def _reannounce_disconnected(self):
        self.reannounced += 1


class _Monitor(mod.PortableDropbotMonitorMixinService, _Base):
    pass


def _monitor(connected):
    guard = PortLeaseGuard(
        lease_holder=lambda port: None,
        acquire_use=lambda port: None,
        clock=lambda: 0.0,
    )

    return _Monitor(
        port_lease_guard=guard, portable_dropbot_connection_active=connected
    )


def test_refused_monitoring_request_reannounces_disconnected():
    monitor = _monitor(connected=False)

    monitor._on_request_refused(START_DEVICE_MONITORING, "", "disconnected")

    assert monitor.reannounced == 1
    assert monitor.refused == [START_DEVICE_MONITORING]


def test_other_refusals_reannounce_nothing():
    monitor = _monitor(connected=False)

    monitor._on_request_refused("portable_dropbot/requests/set_pogo", "", "x")

    assert monitor.reannounced == 0
    assert monitor.refused == ["portable_dropbot/requests/set_pogo"]
