# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The light and fan toggles send every user click, a fast double click
included, never a backend report; a refused or unknown fan set shows the
reported fan state again. publish_message is patched; no Redis."""

# Standard library imports.
import json

# Third-party imports.
import pytest

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    SET_FAN,
    SET_LIGHT_ON,
    LightFanStateUpdated,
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


@pytest.fixture
def pane(monkeypatch, request):
    sent = []
    monkeypatch.setattr(
        status_controller,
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


def _report(handler, light_on, fan_on=None):
    handler._on_light_fan_state_updated_triggered(
        LightFanStateUpdated(light_on=light_on, fan_on=fan_on).model_dump_json()
    )


def test_fast_light_double_toggle_sends_both_clicks(pane):
    model, handler, sent, _controller = pane

    model.light_on = False
    model.light_on = True

    assert sent == [(SET_LIGHT_ON, "False"), (SET_LIGHT_ON, "True")]

    # The reports of both clicks arrive after them; neither is sent back.
    _report(handler, light_on=False)
    _report(handler, light_on=True)

    assert model.light_on is True
    assert len(sent) == 2


def test_fast_fan_double_toggle_sends_both_clicks(pane):
    model, _handler, sent, _controller = pane

    model.fan_state = True
    model.fan_state = False

    assert [json.loads(message)["on"] for _topic, message in sent] == [True, False]
    assert {topic for topic, _message in sent} == {SET_FAN}


def test_refused_fan_set_reverts_the_toggle(pane):
    model, handler, sent, _controller = pane

    model.fan_state = True
    _report(handler, light_on=True, fan_on=None)

    assert model.fan_state is False
    assert len(sent) == 1


def test_reported_fan_state_is_shown_without_sending(pane):
    model, handler, sent, _controller = pane

    _report(handler, light_on=True, fan_on=True)

    assert model.fan_state is True
    assert sent == []
