# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""HV_ENABLE reply statuses judged the vendor's way: only "HV on" answers an
enable and "HV off" a disable; 2-5 are refusals reported as errors, never
logged as OK, and a refused enable publishes realtime mode off without ever
turning it on; leaving realtime mode skips the proxy lock. Plus the halt-clear request.
Hardware-free, no Redis."""

# Standard library imports.
from types import SimpleNamespace

# Third-party imports.
import pytest
from dropbot_portable.halt_tool import HaltClear

# Enthought library imports.
from traits.api import Any, Dict, Int, List, observe

# Microdrop package imports.
from portable_dropbot_controller.services.portable_dropbot_states_setting_mixin_service import (  # noqa: E501
    PortableDropbotStatesSettingMixinService,
)

# Microdrop utils imports.
from microdrop_utils.realtime_mode_mixin import RealtimeModeMixin

decode = PortableDropbotStatesSettingMixinService._hv_enable_outcome


@pytest.mark.parametrize(
    ("enable", "status", "accepted"),
    [
        (True, 0, True),
        (False, 1, True),
        (True, 1, False),
        (True, 2, False),
        (True, 3, False),
        (True, 4, False),
        (True, 5, False),
        (True, None, False),
    ],
)
def test_hv_enable_status_decode(enable, status, accepted):
    assert decode(enable, status)[0] is accepted


def test_refusal_texts_name_the_reason():
    assert "no device" in decode(True, 2)[1]
    assert "24 V" in decode(True, 4)[1]
    assert "halt latched" in decode(True, 5)[1]
    assert decode(True, None)[1] == "no reply"
    assert "unknown" in decode(True, 9)[1]


class _Base(RealtimeModeMixin):
    proxy = Any()
    errors = List()
    #: The HV_ENABLE status byte the fake board answers.
    hv_status = Int()
    halt_reply = Any()
    snapshots = Int()
    voltage = Int(100)
    frequency = Int(10_000)
    #: Every (voltage, frequency) reported to the panes, in order.
    published_setpoints = List()
    #: Context -> the serialize flag each driver call ran with.
    serialized = Dict()
    #: Every realtime mode published, in order.
    published_realtime = List()
    #: Every realtime mode assigned (each one writes the key), in order.
    assigned_realtime = List()

    @observe("realtime_mode")
    def _record_realtime_mode(self, event):
        self.assigned_realtime.append(event.new)

    def _proxy_call(self, context, call, serialize=True):
        self.serialized[context] = serialize

        if context.startswith("HV"):
            return True, SimpleNamespace(status=self.hv_status)

        if context == "halt clear":
            return True, self.halt_reply

        return True, None

    def _publish_realtime_mode(self):
        self.published_realtime.append(self.realtime_mode)

    def _publish_error(self, context, error, level=None):
        self.errors.append(f"{context}: {error}")

    def _publish_status_snapshot(self):
        self.snapshots += 1

    def _publish_actuation_setpoints(self):
        self.published_setpoints.append((self.voltage, self.frequency))


class _Harness(PortableDropbotStatesSettingMixinService, _Base):
    pass


def test_a_refused_hv_enable_is_published_as_an_error():
    harness = _Harness(hv_status=5)

    harness.on_set_realtime_mode_request("True")

    assert harness.errors == [
        "HV enable: REFUSED (halt latched: HALT_STATUS / HALT_CLEAR)"
    ]


@pytest.mark.parametrize("status", [2, 3, 4, 5, None])
def test_a_refused_hv_enable_publishes_realtime_off_and_never_on(status):
    harness = _Harness()
    harness._proxy_call = lambda context, call, serialize=True: (
        True,
        SimpleNamespace(status=status) if status is not None else None,
    )

    harness.on_set_realtime_mode_request("True")

    assert harness.realtime_mode is False
    assert harness.assigned_realtime == [False]
    assert harness.published_realtime == [False]
    assert len(harness.errors) == 1


def test_a_refused_setpoint_sends_the_pane_the_kept_ones():
    harness = _Harness()

    harness.on_set_voltage_request("5000")
    harness.on_set_frequency_request("0")

    assert (harness.voltage, harness.frequency) == (100, 10_000)
    assert harness.published_setpoints == [(100, 10_000), (100, 10_000)]
    assert len(harness.errors) == 2


def test_leaving_realtime_mode_skips_the_proxy_lock():
    harness = _Harness(hv_status=1, realtime_mode=True)

    harness.on_set_realtime_mode_request("False")

    assert harness.serialized == {"HV disable": False, "clear channels": False}
    assert harness.realtime_mode is False
    assert harness.published_realtime == [False]
    assert harness.errors == []


def test_an_accepted_hv_enable_raises_no_error():
    harness = _Harness(hv_status=0)

    harness.on_set_realtime_mode_request("True")

    assert harness.realtime_mode is True

    harness.hv_status = 1
    harness.on_set_realtime_mode_request("False")

    assert harness.errors == []


def test_a_refused_halt_clear_is_an_error_and_republishes_status():
    harness = _Harness(halt_reply=HaltClear(result=2, blocking=0x01, reasons=0x01))

    harness.on_clear_halt_request("")

    assert harness.errors and harness.errors[0].startswith("halt clear: REFUSED")
    assert harness.snapshots == 1


@pytest.mark.parametrize("result", [0, 1])
def test_cleared_or_nothing_latched_is_not_an_error(result):
    harness = _Harness(halt_reply=HaltClear(result=result, blocking=0, reasons=0))

    harness.on_clear_halt_request("")

    assert harness.errors == []
    assert harness.snapshots == 1
