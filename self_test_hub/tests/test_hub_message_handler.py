# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The shared message handler validates with the device's own message
classes, and passes nothing on while they are unset."""

# Standard library imports.
from types import SimpleNamespace

# Third-party imports.
import pytest

# Microdrop package imports.
from template_status_and_controls import base_message_handler

# Local imports.
from ..consts import BaseSelfTestFinished, BaseSelfTestPreflight
from ..message_handlers import hub_message_handler
from ..models.hub_model import BaseSelfTestHubModel
from .fake_provider import FAKE_DEVICE, FakeSelfTestProvider


class FakePreflight(BaseSelfTestPreflight):
    """A device's preflight message, with a field the base lacks."""

    lid_closed: bool = False


BODY = FakePreflight(lid_closed=True).model_dump_json()


@pytest.fixture
def delivered(monkeypatch):
    """The messages handed to the GUI thread; no listener is registered, so
    no broker is needed."""
    messages = []

    monkeypatch.setattr(
        base_message_handler,
        "generate_class_method_dramatiq_listener_actor",
        lambda **options: None,
    )
    monkeypatch.setattr(
        hub_message_handler,
        "GUI",
        SimpleNamespace(invoke_later=lambda apply, message: messages.append(message)),
    )

    return messages


def _handler(**message_classes):
    return hub_message_handler.BaseSelfTestsMessageHandler(
        model=BaseSelfTestHubModel(provider=FakeSelfTestProvider()),
        name=f"{FAKE_DEVICE}_listener",
        **message_classes,
    )


def test_the_devices_own_fields_reach_the_model(delivered):
    handler = _handler(preflight_class=FakePreflight)

    handler._on_self_test_preflight_updated_triggered(BODY)

    assert delivered == [FakePreflight(lid_closed=True)]


def test_a_malformed_message_is_dropped(delivered):
    handler = _handler(preflight_class=FakePreflight)

    handler._on_self_test_preflight_updated_triggered('{"running": "maybe"}')

    assert delivered == []


def test_a_preflight_needs_the_devices_class(delivered):
    handler = _handler()

    with pytest.raises(AttributeError):
        handler._on_self_test_preflight_updated_triggered(BODY)

    assert delivered == []


def test_a_finished_message_needs_the_devices_class(delivered):
    handler = _handler(preflight_class=FakePreflight)
    body = BaseSelfTestFinished(run_id="run").model_dump_json()

    with pytest.raises(AttributeError):
        handler._on_self_test_finished_triggered(body)

    assert delivered == []
