# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# (C) Copyright 2025-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!
"""A connected OpenDrop answers a protocol step's voltage and frequency with
SETPOINT_NOT_CONTROLLED; a disconnected one stays silent, so the step's wait
times out (#1366). No Redis, no hardware."""

# Third-party imports.
import pytest

# Enthought library imports.
from traits.api import Any

# Microdrop package imports.
from dropbot_controller.consts import (
    FREQUENCY_APPLIED,
    PROTOCOL_SET_FREQUENCY,
    PROTOCOL_SET_VOLTAGE,
    SETPOINT_NOT_CONTROLLED,
    VOLTAGE_APPLIED,
)
from opendrop_controller.consts import ACTOR_TOPIC_DICT, PKG
from opendrop_controller.opendrop_controller_base import OpenDropControllerBase
from opendrop_controller.services import (
    opendrop_states_setting_mixin_service as states_service,
)

# Microdrop utils imports.
from microdrop_utils.datetime_helpers import TimestampedMessage

SETPOINTS = [
    (PROTOCOL_SET_VOLTAGE, VOLTAGE_APPLIED),
    (PROTOCOL_SET_FREQUENCY, FREQUENCY_APPLIED),
]


class _Proxy:
    def __init__(self, is_connected=True):
        self.is_connected = is_connected

    def close(self):
        self.is_connected = False


class _Controller(
    states_service.OpenDropStatesSettingMixinService, OpenDropControllerBase
):
    proxy = Any()

    def traits_init(self):
        """Register no listener actor."""


@pytest.fixture
def published(monkeypatch):
    """The ``(topic, payload)`` pairs published, in order."""
    messages = []
    monkeypatch.setattr(
        states_service,
        "publish_message",
        lambda message, topic: messages.append((topic, message)),
    )

    return messages


def _request(controller, topic):
    controller.listener_actor_routine(TimestampedMessage("100", None), topic)


@pytest.mark.parametrize("request_topic, applied_topic", SETPOINTS)
def test_a_connected_board_answers_not_controlled(
    published, request_topic, applied_topic
):
    controller = _Controller(proxy=_Proxy(), opendrop_connection_active=True)

    _request(controller, request_topic)

    assert published == [(applied_topic, SETPOINT_NOT_CONTROLLED)]


@pytest.mark.parametrize("request_topic, applied_topic", SETPOINTS)
@pytest.mark.parametrize(
    "proxy, active",
    [(None, False), (None, True), (_Proxy(is_connected=False), True)],
)
def test_a_disconnected_board_stays_silent(
    published, proxy, active, request_topic, applied_topic
):
    controller = _Controller(proxy=proxy, opendrop_connection_active=active)

    _request(controller, request_topic)

    assert published == []


def test_the_setpoint_topics_are_subscribed_by_name():
    topics = ACTOR_TOPIC_DICT[f"{PKG}_listener"]

    assert PROTOCOL_SET_VOLTAGE in topics
    assert PROTOCOL_SET_FREQUENCY in topics
    assert "dropbot/requests/#" not in topics
