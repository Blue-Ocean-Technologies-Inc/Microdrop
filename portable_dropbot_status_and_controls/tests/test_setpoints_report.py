# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The voltage and frequency spin boxes follow the setpoints the backend
reports, without sending them back; an edit still queued for realtime mode is
kept. publish_message is patched; no Redis."""

# Third-party imports.
import pytest

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    SET_FREQUENCY,
    SET_VOLTAGE,
    ActuationSetpointsUpdated,
)
from portable_dropbot_status_and_controls.controllers import (
    status_controls_pane_controller as status_controller,
)
from portable_dropbot_status_and_controls.message_handlers import (
    message_handler as handler_module,
)
from portable_dropbot_status_and_controls.models.model import (
    PortableDropbotStatusAndControlsModel,
)
from template_status_and_controls import base_controller


@pytest.fixture
def pane(monkeypatch, request):
    sent = []

    # Realtime-mode changes and direct setpoints go out through the base.
    for module in (status_controller, base_controller):
        monkeypatch.setattr(
            module,
            "publish_message",
            lambda topic, message: sent.append((topic, message)),
        )

    model = PortableDropbotStatusAndControlsModel()
    controller = status_controller.PortableDropbotStatusAndControlsController(model)
    handler = handler_module.PortableDropbotStatusAndControlsMessageHandler(
        model=model, name=f"test_{request.node.name}"
    )

    yield model, handler, sent, controller

    handler.teardown()


def _report(handler, voltage, frequency):
    handler._on_actuation_setpoints_updated_triggered(
        ActuationSetpointsUpdated(
            voltage=voltage, frequency=frequency
        ).model_dump_json()
    )


def test_reconnect_report_replaces_the_old_setpoints(pane):
    model, handler, sent, controller = pane
    _report(handler, 100, 10_000)
    model.realtime_mode = True
    model.voltage = 150
    model.frequency = 5_000
    model.realtime_mode = False
    sent.clear()

    # The same values as the first connect's report.
    _report(handler, 100, 10_000)

    assert (model.voltage, model.frequency) == (100, 10_000)
    assert sent == []
    assert controller.message_dict == {}


def test_report_keeps_an_edit_queued_for_realtime(pane):
    model, handler, sent, _controller = pane
    model.voltage = 60

    _report(handler, 100, 5_000)

    assert (model.voltage, model.frequency) == (60, 5_000)

    model.realtime_mode = True

    assert (SET_VOLTAGE, "60") in sent
    assert SET_FREQUENCY not in [topic for topic, _message in sent]


def test_an_edit_after_a_report_is_sent(pane):
    model, handler, sent, _controller = pane
    model.realtime_mode = True
    _report(handler, 100, 5_000)
    sent.clear()

    model.voltage = 110

    assert sent == [(SET_VOLTAGE, "110")]
